"""Tell the owner of each task in agent_tasks__list when the date or pull request that it waited for has come.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.agent_tasks.agent_task_waits_check [--dry-run]

The timer nn-agent-task-waits-check runs it every five minutes on ned-box. It uses no model. A row is due when all the dates
in its #blocked_by have come, all its pull requests are merged or closed, and nothing else there blocks it. Its owner then gets
a message, which starts a parked agent, and after that the program sets the cell to none. An entry that can't be right is
reported to the owner once. The promises are in agent_systems__contract, section 16, and the design in agent_waits__HLD.

~/.local/state/nn-agents/agent_task_waits_check/state.json holds what one run must tell the next: see WaitsState.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find.agent_tasks_next_unblocked_find import (
    AGENT_TASK_CLOSED_STATES,
    AGENT_TASKS_CONFIG_KEY,
    AgentTask,
    AgentTasksTable,
    find_open_blockers,
    names_pull_request_or_date,
    read_agent_tasks_table,
    read_date_blocker,
    read_pull_request_blocker,
)
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import NN_GDOCS_DEFAULT_BIN
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs

TOOL_NAME = "agent_task_waits_check"
EXIT_CODES = {"told": 0, "would_tell": 0, "nothing_to_do": 0}
FALLBACK_RECIPIENT = "agent_systems_manager"  # for a row whose owner no program can message, such as nn-leader on the Mac
REPOSITORY = "nedsnodes/NN"
GH_TIMEOUT_S = 30
WAIT_AFTER_FAILED_MESSAGE = timedelta(hours=1)

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class AgentTaskWaitsCheckPaths:
    config: Path = field(default_factory=nn_agents_config_path)
    state_folder: Path = Path.home() / ".local" / "state" / "nn-agents" / TOOL_NAME

    @property
    def state_file(self) -> Path:
        return self.state_folder / "state.json"


@dataclass
class WaitsState:
    cells_to_clear: dict[str, str]  # task ID: its #blocked_by, for each row whose owner has the message but whose cell isn't set yet
    cells_told_wrong: dict[str, list[str]]  # task ID: each content of its #blocked_by whose errors were told
    failed_messages: dict[str, str]  # recipient: when a message to it last failed


def read_state(file: Path) -> WaitsState:
    if not file.exists():
        return WaitsState({}, {}, {})
    try:
        return WaitsState(**json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"{file}, which says who was told already, can't be read: {type(error).__name__}: {error}") from error


def find_waits(task: AgentTask) -> list[str]:
    """The dates and pull requests in the task's #blocked_by, each once."""
    return [blocker for blocker in dict.fromkeys(task.blocked_by) if names_pull_request_or_date(blocker)]


def ask_pull_request_state(number: int, run: Runner) -> str:
    """open, merged, "closed without a merge" or unknown; raise ValueError if GitHub doesn't say."""
    try:
        done = run(["gh", "api", f"repos/{REPOSITORY}/pulls/{number}"], capture_output=True, text=True, timeout=GH_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"{type(error).__name__}: {error}") from error
    if done.returncode == 1 and "HTTP 404" in done.stderr:
        return "unknown"
    if done.returncode != 0:
        raise ValueError(f"gh exited {done.returncode}: {' '.join(done.stderr.split())[-300:]}")
    try:
        answer = json.loads(done.stdout)
        return "merged" if answer["merged_at"] else {"open": "open", "closed": "closed without a merge"}[answer["state"]]
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(f"gh's answer can't be read: {type(error).__name__}: {error}") from error


def build_message(recipient: str, due: list[AgentTask], wrong: dict[str, list[str]], owners: dict[str, str], pull_requests: dict[int, str]) -> str:
    """wrong: for each row with an entry that can't be right, its ID and errors. owners: of every row named here."""

    def mark_owner(task_id: str) -> str:
        return "" if owners[task_id] == recipient else f" (owner: {owners[task_id]})"

    lines = []
    if due:
        lines.append(
            "What these rows of agent_tasks__list waited for has come, and nothing else blocks them, so go on with their next steps. "
            f"{TOOL_NAME} sets their #blocked_by to none: you don't have to."
        )
        for task in due:
            numbers = {wait: read_pull_request_blocker(wait) for wait in find_waits(task)}
            come = ", ".join(f"{wait} ({'has come' if number is None else pull_requests[number]})" for wait, number in numbers.items())
            lines += [f"- {task.task_id}{mark_owner(task.task_id)}: {task.title}", f"  Waited for: {come}", f"  Next step: {task.next_step}"]
    if wrong:
        lines += ["In these rows of agent_tasks__list, #blocked_by can't be right, so nobody is told when the wait is over. Correct the cell:"]
        lines += [f"- {error}{mark_owner(task_id)}" for task_id, errors in wrong.items() for error in errors]
    if any(owners[task_id] != recipient for task_id in [*(task.task_id for task in due), *wrong]):
        lines += ["No program can message the owners named above: pass their rows on to them. If the owner is unclaimed, see to the row yourself."]
    return "\n".join(lines)


def plan_cell_clear(task: AgentTask) -> str:
    return f"set #blocked_by of {task.task_id} to none"


@dataclass
class WaitsCheck:
    """One run: the table and the state as they were read, and the output as it grows."""

    paths: AgentTaskWaitsCheckPaths
    now: datetime
    dry_run: bool
    run: Runner
    output: dict[str, Any]
    doc_id: str
    agents: dict[str, Any]
    state: WaitsState
    table: AgentTasksTable

    def __post_init__(self) -> None:
        self.rows = [*self.table.tasks, *self.table.tasks_with_bad_blockers]
        self.open_rows = [task for task in self.rows if task.state not in AGENT_TASK_CLOSED_STATES]
        told_as_wrong = {error for task in self.open_rows for error in task.blocker_errors}
        self.output["warnings"] += [error for error in self.table.errors if error not in told_as_wrong]

    def forget_what_is_over(self) -> None:
        """Drop the state of rows that are gone or whose cell was changed, and of messages that failed long enough ago."""
        cells = {task.task_id: task.blocked_by_cell for task in self.rows}
        in_table = cells.keys() | self.table.bad_ids  # the cell of a row that breaks another rule isn't known
        state = self.state
        state.cells_to_clear = {task_id: cell for task_id, cell in state.cells_to_clear.items() if task_id in in_table and cells.get(task_id, cell) == cell}
        state.cells_told_wrong = {task_id: told for task_id, told in state.cells_told_wrong.items() if task_id in in_table}
        state.failed_messages = {
            recipient: failed_at
            for recipient, failed_at in state.failed_messages.items()
            if self.now - datetime.fromisoformat(failed_at) < WAIT_AFTER_FAILED_MESSAGE
        }

    def save_state(self) -> None:
        text = json.dumps(asdict(self.state), indent=1) + "\n"
        if not self.paths.state_file.exists() or self.paths.state_file.read_text(encoding="utf-8") != text:
            write_file_atomically(self.paths.state_file, text, 0o600)

    def ask_pull_request_states(self, tasks: list[AgentTask]) -> dict[int, str]:
        """The state of each pull request that these rows wait for, without those that GitHub couldn't be asked about."""
        states = {}
        for number in sorted({number for task in tasks for blocker in task.blocked_by if (number := read_pull_request_blocker(blocker)) is not None}):
            try:
                states[number] = ask_pull_request_state(number, self.run)
            except ValueError as error:
                self.output["reasons"].append(f"GitHub couldn't be asked about PR-{number}, so the rows that wait for it stay as they are: {error}")
        return states

    def is_due(self, task: AgentTask, pull_requests: dict[int, str]) -> bool:
        def has_come(wait: str) -> bool:
            date = read_date_blocker(wait)
            return date <= self.now if date else pull_requests[read_pull_request_blocker(wait)] != "open"

        waits = find_waits(task)
        by_id = {other.task_id: other for other in self.table.tasks}
        return bool(waits) and all(map(has_come, waits)) and set(find_open_blockers(task, by_id, self.table.bad_ids)) == set(waits)

    def check(self) -> None:
        self.forget_what_is_over()
        to_judge = [task for task in self.open_rows if task.task_id not in self.state.cells_to_clear]
        pull_requests = self.ask_pull_request_states(to_judge)
        due: dict[str, list[AgentTask]] = {}  # by recipient
        wrong: dict[str, dict[str, list[str]]] = {}  # by recipient, then by task ID
        for task in to_judge:
            numbers = [number for blocker in dict.fromkeys(task.blocked_by) if (number := read_pull_request_blocker(blocker)) is not None]
            if any(number not in pull_requests for number in numbers):
                continue
            errors = [
                *task.blocker_errors,
                *(
                    f"Task {task.task_id}: #blocked_by names PR-{number}, but {REPOSITORY} has no such pull request. Fix it in the doc."
                    for number in numbers
                    if pull_requests[number] == "unknown"
                ),
            ]
            recipient = task.owner if task.owner in self.agents else FALLBACK_RECIPIENT
            if errors:
                if task.blocked_by_cell not in self.state.cells_told_wrong.get(task.task_id, []):
                    wrong.setdefault(recipient, {})[task.task_id] = errors
            elif self.is_due(task, pull_requests):
                due.setdefault(recipient, []).append(task)
                self.output["due"].append(task.task_id)
        if not self.dry_run:
            self.save_state()  # before a message goes out, so that a folder that can't be written stops the run first
        for recipient in dict.fromkeys([*due, *wrong]):
            self.tell(recipient, due.get(recipient, []), wrong.get(recipient, {}), pull_requests)
        self.clear_cells()

    def tell(self, recipient: str, due: list[AgentTask], wrong: dict[str, list[str]], pull_requests: dict[int, str]) -> None:
        task_ids = [*(task.task_id for task in due), *wrong]
        if failed_at := self.state.failed_messages.get(recipient):
            self.output["warnings"].append(
                f"{', '.join(task_ids)}: a message to {recipient} failed at {failed_at}, so none is sent to it for an hour after that"
            )
            return
        if self.dry_run:
            self.output["changed"] = True
            self.output["planned_actions"] += [f"message {recipient} about {', '.join(task_ids)}", *map(plan_cell_clear, due)]
            return
        by_id = {task.task_id: task for task in self.rows}
        text = build_message(recipient, due, wrong, {task_id: by_id[task_id].owner for task_id in task_ids}, pull_requests)
        if problem := run_send_named_agent_message(TOOL_NAME, recipient, text, self.run).problem:
            self.state.failed_messages[recipient] = self.now.isoformat()
            self.output["reasons"].append(f"{recipient} may not have been told about {', '.join(task_ids)}: {problem}")
        else:
            self.state.cells_to_clear |= {task.task_id: task.blocked_by_cell for task in due}
            for task_id in wrong:
                self.state.cells_told_wrong.setdefault(task_id, []).append(by_id[task_id].blocked_by_cell)
            self.output["told"] += task_ids
            self.output["changed"] = True
        self.save_state()

    def clear_cells(self) -> None:
        for task in self.open_rows:
            cell = self.state.cells_to_clear.get(task.task_id)
            if cell is None:
                continue
            if self.dry_run:
                self.output["changed"] = True
                self.output["planned_actions"].append(plan_cell_clear(task))
                continue
            try:
                self.set_cell_to_none(task.task_id, cell)
            except NnGdocsError as error:
                changes = (error.output or {}).get("changes") or [{}]
                if error.exit_code == 1 and changes[0].get("status") == "expect_mismatch":
                    self.output["warnings"].append(f"{task.task_id}: somebody changed #blocked_by first, so it was left alone")
                else:
                    self.output["reasons"].append(f"#blocked_by of {task.task_id} couldn't be set to none, which the next run tries again: {error}")
            else:
                del self.state.cells_to_clear[task.task_id]
                self.output["cleared"].append(task.task_id)
                self.output["changed"] = True
        if not self.dry_run:
            self.save_state()

    def set_cell_to_none(self, task_id: str, cell: str) -> None:
        change = {"op": "table_cell_set", "row_key": task_id, "column": "#blocked_by", "text": "none", "expect": cell}
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json") as file:
            json.dump([change], file)
            file.flush()
            try:
                run_nn_gdocs(["doc_change_list_apply", self.doc_id, "--changes", file.name], account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=self.run)
            except NnGdocsError as error:
                if error.exit_code != 0:  # with exit 0 the cell is set, whatever was printed
                    raise


def run_agent_task_waits_check(paths: AgentTaskWaitsCheckPaths, now: datetime, dry_run: bool = False, run: Runner = subprocess.run) -> dict[str, Any]:
    """Tell the owners of the rows whose wait is over, or with dry_run only find them. Return the output, with the exit code."""
    output: dict[str, Any] = {"output_state": "nothing_to_do", "dry_run": dry_run, "changed": False, "due": [], "told": [], "cleared": []}
    output |= {"reasons": [], "warnings": []} | ({"planned_actions": []} if dry_run else {})
    try:
        config = read_nn_agents_config(paths.config)
        doc_id, agents = config.get(AGENT_TASKS_CONFIG_KEY), config.get("agents")
        if not isinstance(doc_id, str) or not isinstance(agents, dict):
            raise NnAgentsConfigError(f"{paths.config} needs {AGENT_TASKS_CONFIG_KEY}, the ID of agent_tasks__list, and agents, an object")
        state = read_state(paths.state_file)
        text = run_nn_gdocs(["read", doc_id, "--link_addresses"], account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=run)["text"]
        WaitsCheck(paths, now, dry_run, run, output, doc_id, agents, state, read_agent_tasks_table(text)).check()
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["reasons"].append(f"the run stopped partway: {type(error).__name__}: {error}")
    if output["reasons"]:
        output["output_state"] = "error"
    elif output["changed"]:
        output["output_state"] = "would_tell" if dry_run else "told"
    return output | {"exit_code": EXIT_CODES.get(output["output_state"], COULD_NOT_ANSWER_EXIT_CODE)}


def main(arguments: Sequence[str] | None = None, paths: AgentTaskWaitsCheckPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.agent_systems.agent_tasks.{TOOL_NAME}",
        description="Tell the owner of each row of agent_tasks__list whose wait for a date or a pull request is over, and set its #blocked_by to none. "
        "Exit 0 if every such owner was told, or there was none; 2 if something failed: see reasons.",
    )
    parser.add_argument("--dry-run", action="store_true", help="only show what is due and what would be done; send and write nothing")
    options = parser.parse_args(arguments)
    output = run_agent_task_waits_check(paths or AgentTaskWaitsCheckPaths(), datetime.now(UTC), dry_run=options.dry_run, run=run)
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.agent_systems.agent_tasks.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
