"""Send an agent a message once it is due: the wait of its task in agent_tasks__list is over, or a message that was kept for its next prompt is due.

Usage:
    uv run --project ~/NN python -m nn.agent_systems.agent_tasks.due_agent_messages_send [--dry-run]

The timer nn-due-agent-messages-send runs it every five minutes on ned-box. It uses no model. A row is due when all the dates
in its #blocked_by have come, all its pull requests are merged or closed, all its tasks are done, dropped or no longer in the
table, and nothing else there blocks it. Its owner then gets a message, which starts a parked agent, and after that the program
sets the cell to none; if others are editing the table just then, the next run does. An entry that can't be right is reported to
the owner once. The owner is also asked once for the reason of a date later than tomorrow, if Next step gives none or the date was moved later
again (task_date_reasons.py). The promises are in agent_systems__contract, section 16, and the design in agent_waits__HLD.

A message that send_named_agent_message kept waits for its receiver's next prompt. Once one has waited 24 hours, or at once if it was kept because
claude failed to send it, all of that agent's waiting messages go out as one ordinary message (agent_systems__contract, section 17). This works also when the task rows can't be
read. An agent gets at most one message in a run, and none for an hour after one failed, whichever of the two kinds it was.

~/.local/state/due_agent_messages_send/state.json holds what one run must tell the next: see WaitsState.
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
    AGENT_TASK_UNCLAIMED_OWNER,
    AGENT_TASKS_CONFIG_KEY,
    AgentTask,
    AgentTasksTable,
    find_open_blockers,
    read_agent_tasks_table,
    read_date_blocker,
    read_pull_request_blocker,
)
from nn.agent_systems.agent_tasks.due_agent_messages_send.task_date_reasons import NewDate, build_date_question, find_new_date, log_new_date
from nn.agent_systems.mini_agents.mini_agent_start.mini_agent_start import NN_GDOCS_DEFAULT_BIN
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.agent_systems.named_agents.waiting_messages__common import (
    AFTER_A_DAY_INTRODUCTION,
    AGENTS_STATE_FOLDER,
    NN_LEADER,
    WAITING_MESSAGES_FOLDER_NAME,
    WaitingMessage,
    keep_message,
    log_delivery,
    read_waiting_messages,
    take_message,
)
from nn.common.command_frame__common import COULD_NOT_ANSWER_EXIT_CODE, ToolArgumentParser, print_tool_output
from nn.common.json_file__common import write_state_file
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import NnGdocsError, run_nn_gdocs

TOOL_NAME = "due_agent_messages_send"
EXIT_CODES = {"told": 0, "would_tell": 0, "nothing_to_do": 0}
FALLBACK_RECIPIENT = "agent_systems_manager"  # for a row whose owner no program can message, such as nn-leader on the Mac
REPOSITORY = "nedsnodes/NN"
GH_TIMEOUT_S = 30
WAIT_AFTER_FAILED_MESSAGE = timedelta(hours=1)
LONGEST_WAIT_FOR_A_PROMPT = timedelta(hours=24)
ROW_IS_GONE = "its row is gone"
EDIT_CONFLICT = "conflict"  # nn-gdocs's output_state when others kept editing the doc, so that it wrote nothing
CELL_OVERTAKEN = {  # by nn-gdocs's status: what somebody did between this run's read and its write
    "expect_mismatch": "somebody changed #blocked_by first, so it was left alone",
    "not_found": "somebody deleted the row first, so there was no #blocked_by to set",
}

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class DueAgentMessagesSendPaths:
    config: Path = field(default_factory=nn_agents_config_path)
    state_folder: Path = Path.home() / ".local" / "state" / TOOL_NAME
    agents_state_folder: Path | None = None  # where messages wait for a prompt; None: leave them alone

    @property
    def state_file(self) -> Path:
        return self.state_folder / "state.json"


@dataclass
class WaitsState:
    cells_to_clear: dict[str, str]  # task ID: its #blocked_by, for each row whose owner has the message but whose cell isn't set yet
    cells_told_wrong: dict[str, list[str]]  # task ID: each content of its #blocked_by whose errors were told
    failed_messages: dict[str, str]  # recipient: when a message to it last failed
    row_dates: dict[str, list[str]] | None = None  # task ID: the date that was asked about or needed no question, after those that it was moved later from


def read_state(file: Path) -> WaitsState:
    if not file.exists():
        return WaitsState({}, {}, {})
    try:
        return WaitsState(**json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(f"{file}, which says who was told already, can't be read: {type(error).__name__}: {error}") from error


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


def build_message(recipient: str, due: dict[str, dict[str, str]], wrong: dict[str, list[str]], questions: list[NewDate], rows: dict[str, AgentTask]) -> str:
    """due: for each due row, its ID and how each wait ended. wrong: for each row with an entry that can't be right, its ID and errors. rows: by ID."""
    owners = {task_id: rows[task_id].owner for task_id in [*due, *wrong, *(question.task.task_id for question in questions)]}

    def mark_owner(task_id: str) -> str:
        return "" if owners[task_id] == recipient else f" (owner: {owners[task_id]})"

    lines = []
    if due:
        lines.append(
            "What these rows of agent_tasks__list waited for has come, and nothing else blocks them, so go on with their next steps. "
            f"{TOOL_NAME} sets their #blocked_by to none: you don't have to."
        )
        for task_id, waits in due.items():
            ended = ", ".join(f"{wait} ({how})" for wait, how in waits.items())
            lines += [f"- {task_id}{mark_owner(task_id)}: {rows[task_id].title}", f"  Waited for: {ended}", f"  Next step: {rows[task_id].next_step}"]
        if any(ROW_IS_GONE in waits.values() for waits in due.values()):
            lines.append(
                f'A task marked "{ROW_IS_GONE}" may be finished, dropped or renamed, or its ID was mistyped. Find out which before you go on. '
                "If it is still open, put its ID in #blocked_by again."
            )
    if wrong:
        lines += ["In these rows of agent_tasks__list, #blocked_by can't be right, so nobody is told when the wait is over. Correct the cell:"]
        lines += [f"- {error}{mark_owner(task_id)}" for task_id, errors in wrong.items() for error in errors]
    if questions:
        lines.append(build_date_question(questions, recipient))
    if unreachable := sorted({*owners.values()} - {recipient, AGENT_TASK_UNCLAIMED_OWNER}):
        lines += [f"No program can message {' or '.join(unreachable)}: pass on what stands above about their rows."]
    if AGENT_TASK_UNCLAIMED_OWNER in owners.values():
        lines += [
            'You don\'t have to do an unclaimed task or give it to anyone: agents pick it by the rules of agent_tasks__runbook, section "Picking a Task".'
        ]
    return "\n".join(lines)


def plan_cell_clear(task: AgentTask) -> str:
    return f"set #blocked_by of {task.task_id} to none"


@dataclass
class CheckRun:
    """One run: the config and the state as they were read, the output as it grows, and the messages that go out."""

    paths: DueAgentMessagesSendPaths
    now: datetime
    dry_run: bool
    run: Runner
    output: dict[str, Any]
    agents: dict[str, Any]
    state: WaitsState
    messaged: set[str] = field(default_factory=set)  # who got a message in this run, or would get one, or may have

    def __post_init__(self) -> None:
        self.state.failed_messages = {
            recipient: failed_at
            for recipient, failed_at in self.state.failed_messages.items()
            if self.now - datetime.fromisoformat(failed_at) < WAIT_AFTER_FAILED_MESSAGE
        }

    def save_state(self) -> None:
        write_state_file(self.paths.state_file, asdict(self.state))

    def find_recipient(self, name: str) -> str:
        return name if name in self.agents else FALLBACK_RECIPIENT

    def may_message(self, recipient: str, about: str) -> bool:
        """Whether no message to recipient failed in the last hour; if one did, warn that what about names waits."""
        failed_at = self.state.failed_messages.get(recipient)
        if failed_at:
            self.output["warnings"].append(f"{about}: a message to {recipient} failed at {failed_at}, so none is sent to it for an hour after that")
        return not failed_at

    def send(self, recipient: str, about: str, text: str, *, can_wait: bool = False, never_keep: bool = False) -> bool:
        """Message recipient; if it isn't sure that it was sent or kept, note the failure and return False. The caller saves the state.

        never_keep: the caller keeps the text itself, so a failure of claude is only a warning.
        """
        self.messaged.add(recipient)
        outcome = run_send_named_agent_message(TOOL_NAME, recipient, text, self.run, can_wait=can_wait, never_keep=never_keep)
        problem = outcome.problem
        if problem:
            self.state.failed_messages[recipient] = self.now.isoformat()
        if problem and never_keep and outcome.claude_failed:
            self.output["warnings"].append(f"{recipient} didn't get {about}, which wait again; this program tries again after an hour: {problem}")
        elif problem:
            self.output["reasons"].append(
                f"{recipient} may not have been told about {about}. The send failed with this answer: {problem.rstrip('.')}. "
                "This program tries again after an hour, so send nothing yourself, even if the answer says to send again. Do the rest of what it says."
            )
        else:
            self.output["changed"] = True
        return not problem

    def plan(self, recipient: str, action: str) -> None:
        self.messaged.add(recipient)
        self.output["changed"] = True
        self.output["planned_actions"].append(action)


@dataclass
class WaitsCheck:
    """The part of a run that is about the task rows: the table as it was read."""

    check_run: CheckRun
    doc_id: str
    table: AgentTasksTable
    dates_to_log: list[NewDate] = field(default_factory=list)  # new dates that needed no question

    def __post_init__(self) -> None:
        self.output, self.state = self.check_run.output, self.check_run.state
        self.rows = [*self.table.tasks, *self.table.tasks_with_bad_blockers]
        self.open_rows = [task for task in self.rows if task.state not in AGENT_TASK_CLOSED_STATES]
        told_as_wrong = {error for task in self.open_rows for error in task.blocker_errors}
        self.output["warnings"] += [error for error in self.table.errors if error not in told_as_wrong]
        self.by_id = {task.task_id: task for task in self.table.tasks}

    def forget_what_is_over(self) -> None:
        """Drop the state of rows that are gone or whose cell was changed."""
        cells = {task.task_id: task.blocked_by_cell for task in self.rows}
        in_table = cells.keys() | self.table.bad_ids  # the cell of a row that breaks another rule isn't known
        state = self.state
        state.cells_to_clear = {task_id: cell for task_id, cell in state.cells_to_clear.items() if task_id in in_table and cells.get(task_id, cell) == cell}
        state.cells_told_wrong = {task_id: told for task_id, told in state.cells_told_wrong.items() if task_id in in_table}
        if state.row_dates is not None:
            state.row_dates = {task_id: dates for task_id, dates in state.row_dates.items() if task_id in in_table}

    def ask_pull_request_states(self, tasks: list[AgentTask]) -> dict[int, str]:
        """The state of each pull request that these rows wait for, without those that GitHub couldn't be asked about."""
        states = {}
        for number in sorted({number for task in tasks for blocker in task.blocked_by if (number := read_pull_request_blocker(blocker)) is not None}):
            try:
                states[number] = ask_pull_request_state(number, self.check_run.run)
            except ValueError as error:
                self.output["reasons"].append(f"GitHub couldn't be asked about PR-{number}, so the rows that wait for it stay as they are: {error}")
        return states

    def is_due(self, task: AgentTask, pull_requests: dict[int, str]) -> bool:
        def has_come(blocker: str) -> bool:
            """False for user, event and an open task."""
            date, number = read_date_blocker(blocker), read_pull_request_blocker(blocker)
            return date <= self.check_run.now if date else number is not None and pull_requests[number] != "open"

        return bool(task.blocked_by) and all(map(has_come, find_open_blockers(task, self.by_id, self.table.bad_ids)))

    def describe_ended_waits(self, task: AgentTask, pull_requests: dict[int, str]) -> dict[str, str]:
        """How each wait of a due row ended."""

        def describe(blocker: str) -> str:
            if read_date_blocker(blocker):
                return "has come"
            if number := read_pull_request_blocker(blocker):
                return pull_requests[number]
            return self.by_id[blocker].state.removeprefix("agent_task_") if blocker in self.by_id else ROW_IS_GONE

        return {blocker: describe(blocker) for blocker in task.blocked_by}

    def record_dates_without_question(self) -> dict[str, list[NewDate]]:
        """Record each new date that needs no question, and return the others, by recipient. The first run asks about none."""
        is_first_run = self.state.row_dates is None
        row_dates = self.state.row_dates = self.state.row_dates or {}
        questions: dict[str, list[NewDate]] = {}
        for task in self.open_rows:
            new_date = None if task.blocker_errors else find_new_date(task, row_dates.get(task.task_id, []), self.check_run.now)
            if new_date is None:
                continue
            if new_date.needs_question and not is_first_run:
                recipient = NN_LEADER if task.owner == NN_LEADER else self.check_run.find_recipient(task.owner)
                questions.setdefault(recipient, []).append(new_date)
                continue
            row_dates[task.task_id] = new_date.dates
            if new_date.is_worth_a_look and not is_first_run:
                self.dates_to_log.append(new_date)
        return questions

    def log_dates(self, dates: list[NewDate], *, asked: bool) -> None:
        for new_date in dates:
            self.output["warnings"] += log_new_date(self.check_run.paths.state_folder, new_date, self.check_run.now, asked=asked)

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
                    f"Task {task.task_id}: #blocked_by names PR-{number}, but {REPOSITORY} has no such pull request. Fix it in the Google Doc agent_tasks__list."
                    for number in numbers
                    if pull_requests[number] == "unknown"
                ),
            ]
            recipient = self.check_run.find_recipient(task.owner)
            if errors:
                if task.blocked_by_cell not in self.state.cells_told_wrong.get(task.task_id, []):
                    wrong.setdefault(recipient, {})[task.task_id] = errors
            elif self.is_due(task, pull_requests):
                due.setdefault(recipient, []).append(task)
                self.output["due"].append(task.task_id)
        questions = self.record_dates_without_question()
        if not self.check_run.dry_run:
            self.check_run.save_state()  # before a message goes out, so that a folder that can't be written stops the run first
            self.log_dates(self.dates_to_log, asked=False)
        for recipient in dict.fromkeys([*due, *wrong, *questions]):
            self.tell(recipient, due.get(recipient, []), wrong.get(recipient, {}), questions.get(recipient, []), pull_requests)
        self.clear_cells()

    def tell(self, recipient: str, due: list[AgentTask], wrong: dict[str, list[str]], questions: list[NewDate], pull_requests: dict[int, str]) -> None:
        task_ids = list(dict.fromkeys([*(task.task_id for task in due), *wrong, *(question.task.task_id for question in questions)]))
        about = ", ".join(task_ids)
        if not self.check_run.may_message(recipient, about):
            return
        if self.check_run.dry_run:
            self.check_run.plan(recipient, f"message {recipient} about {about}")
            self.output["planned_actions"] += map(plan_cell_clear, due)
            return
        rows = {task.task_id: task for task in self.rows}
        text = build_message(recipient, {task.task_id: self.describe_ended_waits(task, pull_requests) for task in due}, wrong, questions, rows)
        is_sent = self.check_run.send(recipient, about, text, can_wait=recipient == NN_LEADER)
        if is_sent:
            self.state.cells_to_clear |= {task.task_id: task.blocked_by_cell for task in due}
            for task_id in wrong:
                self.state.cells_told_wrong.setdefault(task_id, []).append(rows[task_id].blocked_by_cell)
            self.state.row_dates |= {question.task.task_id: question.dates for question in questions}
            self.output["told"] += task_ids
        self.check_run.save_state()
        if is_sent:
            self.log_dates(questions, asked=True)

    def clear_cells(self) -> None:
        for task in self.open_rows:
            cell = self.state.cells_to_clear.get(task.task_id)
            if cell is None:
                continue
            if self.check_run.dry_run:
                self.output["changed"] = True
                self.output["planned_actions"].append(plan_cell_clear(task))
                continue
            try:
                self.set_cell_to_none(task.task_id, cell)
            except NnGdocsError as error:
                answer = error.output or {}
                changes = answer.get("changes") or [{}]
                overtaken = CELL_OVERTAKEN.get(changes[0].get("status")) if error.exit_code == 1 else None
                if overtaken:  # the next run forgets the row, when it reads the table without that cell
                    self.output["warnings"].append(f"{task.task_id}: {overtaken}")
                elif error.exit_code == 1 and answer.get("output_state") == EDIT_CONFLICT:
                    self.output["warnings"].append(
                        f"{task.task_id}: #blocked_by couldn't be set to none, because others were editing the table; the next run tries again"
                    )
                else:
                    self.output["reasons"].append(f"#blocked_by of {task.task_id} couldn't be set to none, which the next run tries again: {error}")
            else:
                del self.state.cells_to_clear[task.task_id]
                self.output["cleared"].append(task.task_id)
                self.output["changed"] = True
        if not self.check_run.dry_run:
            self.check_run.save_state()

    def set_cell_to_none(self, task_id: str, cell: str) -> None:
        change = {"op": "table_cell_set", "row_key": task_id, "column": "#blocked_by", "text": "none", "expect": cell}
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json") as file:
            json.dump([change], file)
            file.flush()
            try:
                run_nn_gdocs(
                    ["doc_change_list_apply", self.doc_id, "--changes", file.name], account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=self.check_run.run
                )
            except NnGdocsError as error:
                if error.exit_code != 0:  # with exit 0 the cell is set, whatever was printed
                    raise


def check_task_rows(check_run: CheckRun, doc_id: object) -> None:
    if not isinstance(doc_id, str):
        raise NnAgentsConfigError(f"{check_run.paths.config} needs {AGENT_TASKS_CONFIG_KEY}, the ID of agent_tasks__list")
    text = run_nn_gdocs(
        ["read", doc_id, "--link_addresses", "--pending_suggestions", "mark"], account="claude", nn_gdocs=NN_GDOCS_DEFAULT_BIN, run=check_run.run
    )["text"]
    WaitsCheck(check_run, doc_id, read_agent_tasks_table(text)).check()


def build_waiting_messages_text(recipient: str, messages: list[WaitingMessage]) -> str:
    """messages: by the agent that they were for, oldest first."""
    lines = [AFTER_A_DAY_INTRODUCTION]
    if former := sorted({message.recipient for message in messages} - {recipient}):
        lines.append(
            f"Those marked as for {' or '.join(former)} come to you because no agent has that name now. "
            "Pass on what still matters to whoever has that agent's work."
        )
    for message in messages:
        mark = "" if message.recipient == recipient else f"--- For {message.recipient}:\n"
        lines.append(f"{mark}{message.show_whole()}")
    return "\n\n".join(lines)


def send_waiting_messages(check_run: CheckRun, agents_state_folder: Path) -> None:
    """Send each agent on ned-box its waiting messages, if one has waited a day or was kept because claude failed to send it."""
    due: dict[str, list[WaitingMessage]] = {}  # by recipient
    for folder in sorted((agents_state_folder / WAITING_MESSAGES_FOLDER_NAME).glob("*")):
        if folder.name == NN_LEADER:  # no program can message it, and it gets prompts all day
            continue
        messages, problems = read_waiting_messages(agents_state_folder, folder.name)
        check_run.output["warnings"] += problems
        if any(message.is_due_at_once or check_run.now - message.kept_at >= LONGEST_WAIT_FOR_A_PROMPT for message in messages):
            due.setdefault(check_run.find_recipient(folder.name), []).extend(messages)
    if not check_run.dry_run:
        check_run.save_state()  # before a message goes out, as for the task rows
    for recipient, messages in due.items():
        names = list(dict.fromkeys(message.recipient for message in messages))
        about = f"the waiting messages for {', '.join(names)}"
        if recipient in check_run.messaged or not check_run.may_message(recipient, about):
            continue
        if check_run.dry_run:
            check_run.plan(recipient, f"message {recipient} with {about}")
            continue
        send_to_recipient(check_run, agents_state_folder, recipient, about, messages)


def send_to_recipient(check_run: CheckRun, agents_state_folder: Path, recipient: str, about: str, messages: list[WaitingMessage]) -> None:
    """Take messages out of waiting first, because the send causes a prompt, at which the hook would add them too."""
    taken: list[WaitingMessage] = []
    is_sent = False
    try:
        for message in messages:
            if take_message(message):
                taken.append(message)
        if not taken:  # a prompt has just delivered them all
            return
        is_sent = check_run.send(recipient, about, build_waiting_messages_text(recipient, taken), never_keep=True)
    finally:
        if not is_sent:
            for message in taken:
                keep_message(message)
    check_run.save_state()
    if is_sent:
        check_run.output["waiting_sent"] += dict.fromkeys(message.recipient for message in taken)
        for message in taken:
            check_run.output["warnings"] += log_delivery(agents_state_folder, message, "after_a_day", check_run.now)


def run_due_agent_messages_send(paths: DueAgentMessagesSendPaths, now: datetime, dry_run: bool = False, run: Runner = subprocess.run) -> dict[str, Any]:
    """Tell the owners of the rows whose wait is over, and send the messages that waited a day, or with dry_run only find both.

    Return the output, with the exit code.
    """
    output: dict[str, Any] = {"output_state": "nothing_to_do", "dry_run": dry_run, "changed": False, "due": [], "told": [], "cleared": []}
    output |= {"waiting_sent": [], "reasons": [], "warnings": []} | ({"planned_actions": []} if dry_run else {})
    try:
        config = read_nn_agents_config(paths.config)
        agents = config.get("agents")
        if not isinstance(agents, dict):
            raise NnAgentsConfigError(f"{paths.config} needs agents, an object")
        check_run = CheckRun(paths, now, dry_run, run, output, agents, read_state(paths.state_file))
        try:
            check_task_rows(check_run, config.get(AGENT_TASKS_CONFIG_KEY))
        except Exception as error:  # noqa: BLE001 - the waiting messages don't depend on the task rows
            output["reasons"].append(f"the check of the task rows stopped partway: {type(error).__name__}: {error}")
        if paths.agents_state_folder:
            send_waiting_messages(check_run, paths.agents_state_folder)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        output["reasons"].append(f"the run stopped partway: {type(error).__name__}: {error}")
    if output["reasons"]:
        output["output_state"] = "error"
    elif output["changed"]:
        output["output_state"] = "would_tell" if dry_run else "told"
    return output | {"exit_code": EXIT_CODES.get(output["output_state"], COULD_NOT_ANSWER_EXIT_CODE)}


def main(arguments: Sequence[str] | None = None, paths: DueAgentMessagesSendPaths | None = None, run: Runner = subprocess.run) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.agent_systems.agent_tasks.{TOOL_NAME}",
        description="Tell the owner of each row of agent_tasks__list whose wait for a date, a pull request or another task is over, and set its #blocked_by to none. "
        "Also ask the owner once for the reason of a date later than tomorrow, and send an agent the messages that have waited a day for its next prompt, or that claude failed to send. "
        "Exit 0 if every such agent was told, or there was none, or a row or message only waits out the hour after a message that failed in an earlier run, "
        "or others were editing the table when a cell was to be set, which the next run then does, or claude failed to send messages that were kept, "
        "which then wait again (see warnings); "
        "2 if something failed in this run: see reasons.",
    )
    parser.add_argument("--dry-run", action="store_true", help="only show what is due and what would be done; send and write nothing")
    options = parser.parse_args(arguments)
    output = run_due_agent_messages_send(
        paths or DueAgentMessagesSendPaths(agents_state_folder=AGENTS_STATE_FOLDER), datetime.now(UTC), dry_run=options.dry_run, run=run
    )
    del output["exit_code"]  # print_tool_output takes it from the same table
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: run it as: uv run --project ~/NN python -m nn.agent_systems.agent_tasks.{TOOL_NAME}", file=sys.stderr)
    sys.exit(2)
