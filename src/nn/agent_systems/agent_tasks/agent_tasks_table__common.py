"""Read the task table of agent_tasks__list from the text of that doc, and tell which tasks are blocked.

agent_systems__contract, section 6, has the rules that a row must keep. The text comes from `nn-gdocs read` with --pending_suggestions mark, and
the table is read as it stands before those suggestions.

A task is open unless it is done or dropped. An ID in #blocked_by that isn't in the table blocks nothing, because the rows of finished tasks are
deleted. The reserved IDs user, meaning "waits on the user's answer", and event, meaning "waits on what the row's next step names", always block.
So do a date and a pull request: due_agent_messages_send checks those, and sets the cell to none once nothing in it blocks any more.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.nn_agents_config__common import NnAgentsConfigError, read_nn_agents_config
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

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
AGENT_TASK_UNCLAIMED_OWNER = "unclaimed"
# Reserved #blocked_by IDs (agent_tasks__runbook, The Task Record), which always block and are never task IDs: "waits on the user's answer",
# and "waits on something else outside the table, such as another agent's work".
AGENT_TASK_RESERVED_BLOCKERS = ("user", "event")
AGENT_TASKS_TABLE_HEADER = ("id", "title", "owner", "$task_progress", "#blocked_by", "nn_savings", "nn_cost", "next step")

_TASK_ID_RE = re.compile(r"^(?=.*[a-z])[a-z0-9]+(?:-[a-z0-9]+)*$")
# What looks like a pull request or a date is never a task ID, also when it isn't a valid one, such as pr-700 or 2027-02-30.
_PULL_REQUEST_OR_DATE_FORM_RE = re.compile(r"pr-[0-9]+|[0-9]{4}-[0-9]{2}-[0-9]{2}(?:t[0-9]{2}:[0-9]{2})?", re.IGNORECASE)
_PULL_REQUEST_RE = re.compile(r"PR-([1-9][0-9]*)")
_DATE_HOUR = 9  # a date without a time has come at 09:00
_MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)\s]*\)")
_CELL_END_RE = re.compile(r"(?<!\\)\|")  # nn-gdocs read writes a | that is part of a cell as \|
_NO_BLOCKERS = ("", "none", "-", "—")


class AgentTasksError(Exception):
    """The config or the task table is missing or unusable. The text says what to fix."""


@dataclass(frozen=True)
class AgentTask:
    """One row of the table in agent_tasks__list."""

    task_id: str
    title: str
    owner: str
    state: str  # without the $, e.g. "agent_task_priced"
    blocked_by: tuple[str, ...]
    next_step: str
    blocked_by_cell: str = ""  # the words of the whole cell
    blocker_errors: tuple[str, ...] = ()  # one for each entry of #blocked_by that breaks a rule


@dataclass(frozen=True)
class AgentTasksTable:
    """The rows that break no rule, and an error for each that does."""

    tasks: list[AgentTask]
    errors: list[str]
    bad_ids: frozenset[str]
    tasks_with_bad_blockers: list[AgentTask]  # the rows in which only #blocked_by breaks a rule


def _split_table_row(line: str) -> list[str]:
    inner = line.strip()
    inner = inner.removeprefix("|")
    inner = inner.removesuffix("|")
    return [cell.strip().replace(r"\|", "|") for cell in _CELL_END_RE.split(inner)]


def _unlink(cell: str) -> str:
    return _MARKDOWN_LINK_RE.sub(r"\1", cell).replace("*", "").strip()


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
            "Fix that row in the Google Doc agent_tasks__list (a stray | or a missing cell)."
        )
    raw_id, title, raw_owner, raw_state, raw_blocked_by, _, _, next_step = cells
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
    return AgentTask(
        task_id=task_id,
        title=title,
        owner=owner,
        state=state,
        blocked_by=blocked_by,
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
            f"| {' | '.join(AGENT_TASKS_TABLE_HEADER)} | (case ignored). Restore that header row in that Google Doc."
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


def find_open_blockers(task: AgentTask, by_id: dict[str, AgentTask], bad_ids: frozenset[str]) -> list[str]:
    """What task still waits on: its reserved blockers, dates and pull requests, its blockers that are open tasks in the table, and those whose row is bad."""
    always_block = {*AGENT_TASK_RESERVED_BLOCKERS, *bad_ids}
    return [b for b in task.blocked_by if b in always_block or names_pull_request_or_date(b) or (b in by_id and by_id[b].state not in AGENT_TASK_CLOSED_STATES)]


def read_agent_tasks_doc_id(config_path: Path) -> str:
    """Return the ID of the doc agent_tasks__list from the nn-agents config file."""
    try:
        doc_id = read_nn_agents_config(config_path).get(AGENT_TASKS_CONFIG_KEY)
    except NnAgentsConfigError as error:
        raise AgentTasksError(f'{error}. Correct the file, which other NN tools read too and whose key "{AGENT_TASKS_CONFIG_KEY}" is needed here.') from error
    if not isinstance(doc_id, str) or not doc_id.strip():
        raise AgentTasksError(
            f'{config_path} has no "{AGENT_TASKS_CONFIG_KEY}" key. Add the ID of agent_tasks__list under that key (find the doc in the NN Drive folder).'
        )
    return doc_id.strip()
