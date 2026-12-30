"""Find the open, unblocked tasks in agent_tasks__list, best NN_savings-to-NN_cost ratio first (agent_tasks__runbook, Picking a Task).

Plain code, no model. It reads the Drive doc agent_tasks__list with `nn-gdocs read`, parses its one task
table, and prints one JSON object listing the tasks that are open (not $agent_task_done or
$agent_task_dropped) and unblocked (every #blocked_by task is done or dropped, or no longer in the table,
because the rows of finished tasks are deleted). The reserved blocker IDs user, meaning "waits on the user's answer",
and event, meaning "waits on what the row's next step names", always block. So do a date and a pull request: once nothing
in the cell blocks any more, due_agent_messages_send sets it to none. It lists the tasks of every owner, only those of
one --owner, or only those --pickable-by one named agent may take (agent_tasks__runbook, Picking a Task: its
own rows, plus unclaimed rows at $agent_task_priced or later whose ratio passes: above 4 if either price is an
estimate, marked "about", and at least 1.5 if neither is). Blockers are resolved against the whole table before the
owner filter, so a task blocked by another owner's task stays blocked. Order: priced tasks by NN_savings/NN_cost ratio descending, ties broken by
how many open tasks each one blocks, then by ID; tasks with no price yet come last.

The doc ID comes from ~/.config/nn-agents/nn-agents.json, key "agent_tasks_id" (Drive IDs stay out of
Git), unless --doc-id is given. Pending suggestions in the doc are not applied: the table is read as it
stands before them.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.pinfo.docs_system.docs_export.docs_export import resolve_nn_gdocs_bin
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

_TOOL_NAME = "agent_tasks_next_unblocked_find"
_SUBPROCESS_TIMEOUT_S = 120.0
_EXIT_CODES = {"found": 0, "none": 1}

AGENT_TASKS_CONFIG_PATH = nn_agents_config_path()
AGENT_TASKS_CONFIG_KEY = "agent_tasks_id"
AGENT_TASK_STATES = (
    "agent_task_proposed",
    "agent_task_priced",
    "agent_task_researched",
    "agent_task_tested",
    "agent_task_vetted",
    "agent_task_done",
    "agent_task_dropped",
)
AGENT_TASK_CLOSED_STATES = ("agent_task_done", "agent_task_dropped")
AGENT_TASK_MAYBE_UNPRICED_STATES = ("agent_task_proposed", *AGENT_TASK_CLOSED_STATES)  # done: a small job that only waited has no price
AGENT_TASK_UNCLAIMED_OWNER = "unclaimed"
# Reserved #blocked_by IDs (agent_tasks__runbook, The Task Record), which always block and are never task IDs: "waits on the user's answer",
# and "waits on something else outside the table, such as another agent's work".
AGENT_TASK_RESERVED_BLOCKERS = ("user", "event")
# The ratio that an unclaimed row needs to be taken unasked (agent_tasks__runbook, The Cost-Benefit Line). With an estimate it must be above 4: the
# task is then still worth doing if the savings turn out to be half as much and the cost twice as much.
AGENT_TASK_PICK_ESTIMATE_RATIO_ABOVE = Decimal(4)
AGENT_TASK_PICK_MEASURED_MIN_RATIO = Decimal("1.5")
AGENT_TASKS_TABLE_HEADER = ("id", "title", "owner", "$task_progress", "#blocked_by", "nn_savings", "nn_cost", "next step")

_TASK_ID_RE = re.compile(r"^(?=.*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*$")
# What looks like a pull request or a date is never a task ID, also when it isn't a valid one, such as pr-700 or 2027-02-30.
_PULL_REQUEST_OR_DATE_FORM_RE = re.compile(r"pr-[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}(?:t[0-9]{2}:[0-9]{2})?", re.IGNORECASE)
_PULL_REQUEST_RE = re.compile(r"PR-([1-9][0-9]*)")
_DATE_HOUR = 9  # a date without a time has come at 09:00
_PRICE_RE = re.compile(r"^(?P<about>about\s+)?(?P<amount>\d+(?:\.\d+)?)$", re.IGNORECASE)
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)\s]*\)")
_CELL_END_RE = re.compile(r"(?<!\\)\|")  # nn-gdocs read writes a | that is part of a cell as \|
_NO_BLOCKERS = ("", "none", "-", "—")

PARK_COMMAND = "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park"
NEVER_PARKS = "nn-leader"

Runner = Callable[[list[str]], subprocess.CompletedProcess[str]]


class AgentTasksError(Exception):
    """The tool could not answer: config, nn-gdocs or the task table is missing or unusable (exit 2)."""


@dataclass(frozen=True)
class AgentTask:
    """One row of the table in agent_tasks__list."""

    task_id: str
    title: str
    owner: str
    state: str  # without the $, e.g. "agent_task_priced"
    blocked_by: tuple[str, ...]
    nn_savings: float | None
    nn_cost: float | None
    price_is_estimate: bool
    next_step: str
    blocked_by_cell: str = ""  # the words of the whole cell
    blocker_errors: tuple[str, ...] = ()  # one for each entry of #blocked_by that breaks a rule

    @property
    def ratio(self) -> float | None:
        if self.nn_savings is None or self.nn_cost is None:
            return None
        return self.nn_savings / self.nn_cost


@dataclass(frozen=True)
class AgentTasksTable:
    """The rows that break no rule, and an error for each that does."""

    tasks: list[AgentTask]
    errors: list[str]
    bad_ids: frozenset[str]
    tasks_with_bad_blockers: list[AgentTask]  # the rows in which only #blocked_by breaks a rule


@dataclass
class AgentTasksFindResult:
    """The JSON the tool prints."""

    owner: str | None
    tasks: list[dict[str, Any]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def output_state(self) -> str:
        return "found" if self.tasks else "none"

    def to_json(self) -> dict[str, Any]:
        return {
            "output_state": self.output_state,
            "owner": self.owner,
            "next_task_id": self.tasks[0]["id"] if self.tasks else None,
            "tasks": self.tasks,
            "reasons": self.reasons,
            "warnings": self.warnings,
        }


def _split_table_row(line: str) -> list[str]:
    inner = line.strip()
    inner = inner.removeprefix("|")
    inner = inner.removesuffix("|")
    return [cell.strip().replace(r"\|", "|") for cell in _CELL_END_RE.split(inner)]


def _unlink(cell: str) -> str:
    return _MARKDOWN_LINK_RE.sub(r"\1", cell).replace("*", "").strip()


def _parse_price(cell: str, task_id: str, column: str) -> tuple[float, bool] | None:
    if not cell:
        return None
    match = _PRICE_RE.match(cell)
    if not match:
        raise AgentTasksError(
            f'Task {task_id}: {column} "{cell}" is not a price. Write a number of minutes over 1,000 days, as NN_glossary defines {column}, '
            'with "about" in front when it is an estimate (for example "about 300" or "0.5"), then run this tool again.'
        )
    return float(match.group("amount")), bool(match.group("about"))


def read_pull_request_blocker(blocker: str) -> int | None:
    """The number of the pull request that an entry of #blocked_by names, or None if it names none."""
    match = _PULL_REQUEST_RE.fullmatch(blocker)
    return int(match[1]) if match else None


def read_date_blocker(blocker: str) -> datetime | None:
    """The moment that an entry of #blocked_by names, or None if it names none."""
    if not _PULL_REQUEST_OR_DATE_FORM_RE.fullmatch(blocker):
        return None  # strptime alone would also take 2027-1-2
    try:
        if "T" in blocker:
            return datetime.strptime(blocker, "%Y-%m-%dT%H:%M").replace(tzinfo=PACIFIC)
        return datetime.strptime(blocker, "%Y-%m-%d").replace(hour=_DATE_HOUR, tzinfo=PACIFIC)
    except ValueError:
        return None


def names_pull_request_or_date(blocker: str) -> bool:
    return read_pull_request_blocker(blocker) is not None or read_date_blocker(blocker) is not None


def _find_blocker_error(blocker: str, task_id: str) -> str | None:
    if blocker == task_id:
        return f"Task {task_id} lists itself in #blocked_by. Remove it there."
    if names_pull_request_or_date(blocker) or (_TASK_ID_RE.match(blocker) and not _PULL_REQUEST_OR_DATE_FORM_RE.fullmatch(blocker)):
        return None
    return (
        f'Task {task_id}: #blocked_by holds "{blocker}", which is not a kebab-case task ID, user, event, a pull request such as PR-700, '
        "or a date such as 2027-01-02 or 2027-01-02T14:00. Fix it in the Google Doc agent_tasks__list."
    )


def _parse_agent_task_row(cells: list[str], line_number: int) -> AgentTask:
    if len(cells) != len(AGENT_TASKS_TABLE_HEADER):
        raise AgentTasksError(
            f"Line {line_number} of agent_tasks__list, which begins with {_unlink(cells[0])!r}, has {len(cells)} cells, not {len(AGENT_TASKS_TABLE_HEADER)}. "
            "Fix that row in the Google Doc agent_tasks__list (a stray | or a missing cell), then run this tool again."
        )
    raw_id, title, raw_owner, raw_state, raw_blocked_by, raw_savings, raw_cost, next_step = cells
    task_id = _unlink(raw_id)
    if not _TASK_ID_RE.match(task_id) or _PULL_REQUEST_OR_DATE_FORM_RE.fullmatch(task_id):
        raise AgentTasksError(
            f'Line {line_number}: task ID "{task_id}" is not a kebab-case ID (lowercase letters, digits and single hyphens, '
            "with at least one letter, and not in the form of a pull request or a date). Fix it in the Google Doc agent_tasks__list."
        )
    owner = _unlink(raw_owner)
    if not owner:
        raise AgentTasksError(f'Task {task_id}: Owner is blank. Write a named agent from agents_roster, or "unclaimed".')
    state = _unlink(raw_state).removeprefix("$")
    if _unlink(raw_state) != f"${state}" or state not in AGENT_TASK_STATES:
        raise AgentTasksError(
            f'Task {task_id}: $task_progress "{raw_state}" is not one of {", ".join("$" + s for s in AGENT_TASK_STATES)}. Fix it in the Google Doc agent_tasks__list.'
        )
    blocked_by_cell = _unlink(raw_blocked_by)
    if blocked_by_cell.lower() in _NO_BLOCKERS:
        blocked_by: tuple[str, ...] = ()
    else:
        blocked_by = tuple(part.strip().removeprefix("#") for part in blocked_by_cell.split(",") if part.strip())
    savings = _parse_price(_unlink(raw_savings), task_id, "NN_savings")
    cost = _parse_price(_unlink(raw_cost), task_id, "NN_cost")
    if (savings is None) != (cost is None):
        raise AgentTasksError(f"Task {task_id}: fill in both NN_savings and NN_cost, or leave both blank. Fix it in the Google Doc agent_tasks__list.")
    if savings is None and state not in AGENT_TASK_MAYBE_UNPRICED_STATES:
        raise AgentTasksError(
            f"Task {task_id} is ${state} but has no price; every task past $agent_task_proposed needs NN_savings and NN_cost, unless it is done or dropped. Fill them in."
        )
    if cost is not None and cost[0] <= 0:
        raise AgentTasksError(f"Task {task_id}: NN_cost is 0; every task costs something to maintain. Write a small positive cost (for example about 10).")
    return AgentTask(
        task_id=task_id,
        title=title,
        owner=owner,
        state=state,
        blocked_by=blocked_by,
        nn_savings=savings[0] if savings else None,
        nn_cost=cost[0] if cost else None,
        price_is_estimate=bool((savings and savings[1]) or (cost and cost[1])),
        next_step=next_step,
        blocked_by_cell=blocked_by_cell,
        blocker_errors=tuple(error for blocker in dict.fromkeys(blocked_by) if (error := _find_blocker_error(blocker, task_id))),
    )


def _read_column_names(line: str) -> tuple[str, ...]:
    return tuple(_unlink(cell).lower() for cell in _split_table_row(line))


def read_agent_tasks_table(text: str) -> AgentTasksTable:
    """Read the one task table in the doc text from `nn-gdocs read`; raise AgentTasksError only if there is no such table."""
    lines = remove_suggestion_markers(text).split("\n")  # not splitlines(): a soft line break in a cell doesn't end the row
    header_index = next(
        (i for i, line in enumerate(lines) if line.lstrip().startswith("|") and _read_column_names(line) == AGENT_TASKS_TABLE_HEADER),
        None,
    )
    if header_index is None:
        raise AgentTasksError(
            "No task table found in agent_tasks__list: no table has the header row "
            f"| {' | '.join(AGENT_TASKS_TABLE_HEADER)} | (case ignored). Restore that header row in that Google Doc, then run this tool again."
        )
    tasks: list[AgentTask] = []
    errors: list[str] = []
    bad_ids: set[str] = set()
    for offset, line in enumerate(lines[header_index + 1 :], start=header_index + 2):
        if not line.lstrip().startswith("|"):
            break
        cells = _split_table_row(line)
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue  # the separator row, or an empty row
        try:
            task = _parse_agent_task_row(cells, offset)
        except AgentTasksError as error:
            errors.append(str(error))
            bad_ids.add(_unlink(cells[0]))
        else:
            tasks.append(task)
            errors.extend(task.blocker_errors)
    ids = [task.task_id for task in tasks]
    duplicates = sorted({task_id for task_id in ids if ids.count(task_id) > 1})
    if duplicates:
        errors.append(f"Task IDs must be unique, but {', '.join(duplicates)} appear more than once. Rename one of each in the Google Doc agent_tasks__list.")
        bad_ids.update(duplicates)
    for reserved in AGENT_TASK_RESERVED_BLOCKERS:
        if reserved in ids:
            errors.append(
                f'Task ID "{reserved}" in agent_tasks__list is reserved for #blocked_by. '
                "Give that task another ID in kebab-case (lowercase letters, digits and single hyphens)."
            )
            bad_ids.add(reserved)
    tasks_with_bad_blockers = [task for task in tasks if task.blocker_errors and task.task_id not in bad_ids]
    bad_ids.update(task.task_id for task in tasks_with_bad_blockers)
    return AgentTasksTable([task for task in tasks if task.task_id not in bad_ids], errors, frozenset(bad_ids), tasks_with_bad_blockers)


def parse_agent_tasks_table(text: str) -> list[AgentTask]:
    """Every row of the task table; raise AgentTasksError if it is missing or a row breaks a rule."""
    table = read_agent_tasks_table(text)
    if table.errors:
        raise AgentTasksError(table.errors[0])
    return table.tasks


def agent_task_is_pickable_by(task: AgentTask, name: str) -> bool:
    """Whether named agent name may take task unasked: its own row, or an unclaimed, priced row that passes."""
    if task.owner == name:
        return True
    if task.owner != AGENT_TASK_UNCLAIMED_OWNER or task.state == "agent_task_proposed" or task.nn_savings is None or task.nn_cost is None:
        return False
    # As decimals, because in floating point 0.6 / 0.15 isn't exactly 4.
    savings, cost = Decimal(str(task.nn_savings)), Decimal(str(task.nn_cost))
    if task.price_is_estimate:
        return savings > AGENT_TASK_PICK_ESTIMATE_RATIO_ABOVE * cost
    return savings >= AGENT_TASK_PICK_MEASURED_MIN_RATIO * cost


def find_open_blockers(task: AgentTask, by_id: dict[str, AgentTask], bad_ids: frozenset[str] = frozenset()) -> list[str]:
    """What task still waits on: its reserved blockers, dates and pull requests, its blockers that are open tasks in the table, and those whose row is bad."""
    always_block = {*AGENT_TASK_RESERVED_BLOCKERS, *bad_ids}
    return [b for b in task.blocked_by if b in always_block or names_pull_request_or_date(b) or (b in by_id and by_id[b].state not in AGENT_TASK_CLOSED_STATES)]


def find_agent_tasks_next_unblocked(
    tasks: list[AgentTask], owner: str | None = None, pickable_by: str | None = None, github_account: str | None = None
) -> AgentTasksFindResult:
    """Return the open, unblocked tasks (of one owner, or that one agent may take, if given), best ratio first.

    github_account: that of pickable_by, for the command that parks it.
    """
    if owner is not None and pickable_by is not None:
        raise AgentTasksError("give --owner or --pickable-by, not both")
    by_id = {task.task_id: task for task in tasks}
    open_tasks = [task for task in tasks if task.state not in AGENT_TASK_CLOSED_STATES]
    blocking: dict[str, list[str]] = {task.task_id: [] for task in tasks}
    for task in open_tasks:
        for blocker in task.blocked_by:
            if blocker in blocking:
                blocking[blocker].append(task.task_id)
    open_blockers = {task.task_id: find_open_blockers(task, by_id) for task in open_tasks}
    candidates = [
        task for task in open_tasks if (owner is None or task.owner == owner) and (pickable_by is None or agent_task_is_pickable_by(task, pickable_by))
    ]
    unblocked = [task for task in candidates if not open_blockers[task.task_id]]
    priced = sorted((t for t in unblocked if t.ratio is not None), key=lambda t: (-round(t.ratio or 0.0, 2), -len(blocking[t.task_id]), t.task_id))
    unpriced = sorted((t for t in unblocked if t.ratio is None), key=lambda t: t.task_id)
    result = AgentTasksFindResult(owner=owner if pickable_by is None else pickable_by)
    for task in [*priced, *unpriced]:
        result.tasks.append(
            {
                "id": task.task_id,
                "title": task.title,
                "owner": task.owner,
                "state": task.state,
                "blocked_by": list(task.blocked_by),
                "blocking": blocking[task.task_id],
                "nn_savings": task.nn_savings,
                "nn_cost": task.nn_cost,
                "price_is_estimate": task.price_is_estimate,
                "ratio": round(task.ratio, 2) if task.ratio is not None else None,
                "next_step": task.next_step,
            }
        )
    if unpriced:
        result.warnings.append(
            f"Not yet priced, listed last: {', '.join(t.task_id for t in unpriced)}. Pricing one is its next step, unless it is a small job that was only waiting."
        )
    if not result.tasks:
        whose = f"owner {owner}" if owner else f"{pickable_by} to take" if pickable_by else "any owner"
        park = "end your turn." if pickable_by == NEVER_PARKS else f"park: {PARK_COMMAND} {pickable_by} {github_account or 'GITHUB-ACCOUNT'}"
        blocked = [t for t in candidates if open_blockers[t.task_id]]
        if blocked:
            detail = "; ".join(f"{t.task_id} waits on {', '.join(open_blockers[t.task_id])}" for t in blocked)
            next_move = f" Clear a blocker that is your own job; otherwise {park}" if pickable_by else ""
            result.reasons.append(f"No open, unblocked task for {whose}. Blocked: {detail}.{next_move}")
        else:
            pick = (
                'In that Google Doc, pick a task whose Owner is "unclaimed" by the rules of agent_tasks__runbook, section "Picking a Task", '
                "and write your agent name as its Owner, or propose a new task there."
            )
            next_move = f"Propose a task there, or {park}" if pickable_by else pick
            result.reasons.append(f"No open task for {whose} in agent_tasks__list. {next_move}")
    return result


def read_agent_tasks_doc_id(config_path: Path) -> str:
    """Return the ID of the doc agent_tasks__list from the nn-agents config file."""
    try:
        doc_id = read_nn_agents_config(config_path).get(AGENT_TASKS_CONFIG_KEY)
    except NnAgentsConfigError as error:
        raise AgentTasksError(
            f'{error}. Correct the file, which other NN tools read too and whose key "{AGENT_TASKS_CONFIG_KEY}" is needed here, or pass --doc-id DOC-ID.'
        ) from error
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise AgentTasksError(
            f'{config_path} has no "{AGENT_TASKS_CONFIG_KEY}" key. Add the ID of agent_tasks__list under that key '
            "(find the doc in the NN Drive folder), or pass --doc-id DOC-ID."
        )
    return doc_id.strip()


def read_github_account(config_path: Path, name: str) -> str | None:
    """The GitHub account of the named agent, or None if the config doesn't give one: only a message needs it."""
    try:
        account = read_nn_agents_config(config_path)["agents"][name]["github_account"]
    except (NnAgentsConfigError, KeyError, TypeError):
        return None
    return account if isinstance(account, str) else None


def read_agent_tasks_doc_text(doc_id: str, nn_gdocs_bin: str, account: str, run: Runner) -> str:
    """Read the doc's text with `nn-gdocs read`; raise AgentTasksError if the read fails."""
    command = [nn_gdocs_bin, "--account", account, "read", doc_id, "--link_addresses", "--pending_suggestions", "mark"]
    try:
        completed = run(command)
    except (OSError, subprocess.SubprocessError) as error:
        raise AgentTasksError(f"nn-gdocs read failed to run: {error}") from error
    if completed.returncode != 0:
        cause = " ".join((completed.stderr or "").split())[-300:] or "no message"
        raise AgentTasksError(
            f"nn-gdocs read {doc_id} exited {completed.returncode}: {cause}. If the doc was not found, check {AGENT_TASKS_CONFIG_KEY} in the "
            "nn-agents config and that this account can open the doc; otherwise run this tool again once."
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise AgentTasksError(f"nn-gdocs read {doc_id} printed no JSON object; run it by hand to see what it printed.") from error
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise AgentTasksError(f'nn-gdocs read {doc_id} returned JSON without a "text" field.')
    return text


def _run_subprocess(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=False, capture_output=True, text=True, timeout=_SUBPROCESS_TIMEOUT_S)


def _build_parser() -> ToolArgumentParser:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog="uv run python -m nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find",
        description=(
            "List the open, unblocked tasks in agent_tasks__list, best NN_savings-to-NN_cost ratio first. "
            "Exit 0 if at least one was found, 1 if none, 2 if it could not tell."
        ),
    )
    parser.add_argument("--owner", default=None, help="Only tasks owned by this named agent (exact match; use 'unclaimed' for unowned tasks).")
    parser.add_argument(
        "--pickable-by",
        default=None,
        metavar="NAME",
        help=(
            "Only tasks this named agent may take unasked: its own, plus unclaimed ones at $agent_task_priced or later whose ratio is above "
            f"{AGENT_TASK_PICK_ESTIMATE_RATIO_ABOVE} if either price has 'about', or at least {AGENT_TASK_PICK_MEASURED_MIN_RATIO} if neither has."
        ),
    )
    parser.add_argument("--doc-id", default=None, help=f"ID of the doc agent_tasks__list; defaults to {AGENT_TASKS_CONFIG_KEY} in the config file.")
    parser.add_argument("--config", type=Path, default=AGENT_TASKS_CONFIG_PATH, help="nn-agents config file (default: %(default)s).")
    parser.add_argument(
        "--account",
        default=os.environ.get("NN_GDOCS_ACCOUNT") or "claude",
        help="nn-gdocs account to read with (default: NN_GDOCS_ACCOUNT if it is set, otherwise claude).",
    )
    parser.add_argument("--nn-gdocs-bin", default=None, help="Path to the nn-gdocs CLI (default: NN_GDOCS_BIN, the nn-gdocs venv, or PATH).")
    return parser


def run_agent_tasks_next_unblocked_find_cli(argv: list[str] | None = None, run: Runner = _run_subprocess) -> int:
    args = _build_parser().parse_args(argv)
    try:
        doc_id = args.doc_id or read_agent_tasks_doc_id(args.config)
        text = read_agent_tasks_doc_text(doc_id, resolve_nn_gdocs_bin(args.nn_gdocs_bin), args.account, run)
        github_account = read_github_account(args.config, args.pickable_by) if args.pickable_by else None
        result = find_agent_tasks_next_unblocked(parse_agent_tasks_table(text), args.owner, args.pickable_by, github_account)
    except Exception as error:  # noqa: BLE001 - required top-level CLI catch (JSON error + exit 2)
        one_line = " ".join(str(error).split()) or type(error).__name__
        output = {"output_state": "error", "owner": args.owner, "tasks": [], "reasons": [one_line], "warnings": []}
        return print_tool_output(_TOOL_NAME, output, _EXIT_CODES)
    return print_tool_output(_TOOL_NAME, result.to_json(), _EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find\n")
    sys.exit(2)
