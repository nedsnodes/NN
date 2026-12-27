"""Find tasks that wait for the user although no question on user_tasks__list asks them, and tell their owners.

Such a task waits forever: its owner thinks that the user was asked, and the user has never seen the question. The
promises are in maintenance__contract, section 16. This only reads the two pages.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nn.agent_systems.agent_tasks.agent_tasks_next_unblocked_find.agent_tasks_next_unblocked_find import (
    AGENT_TASK_CLOSED_STATES,
    AgentTask,
    parse_agent_tasks_table,
)
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.common.nn_agents_config__common import NnAgentsConfigError, nn_agents_config_path, read_nn_agents_config
from nn.common.nn_gdocs_run__common import run_nn_gdocs
from nn.operations.maintenance.instructions_export_drift_check.instructions_export_drift_check import SEEN_KEEP
from nn.operations.maintenance.reported_items__common import read_reported_items
from nn.tools.gdocs_tools.remove_suggestion_markers import remove_suggestion_markers

_TOOL_NAME = "agent_task_user_questions_check"
SENDER = "agent-task-user-questions-check"
FALLBACK_RECIPIENT = "maintenance_manager"  # for a row whose owner no program can message, such as nn-leader on the Mac
AGENT_TASKS_TITLE = "agent_tasks__list"
USER_TASKS_TITLE = "user_tasks__list"
TASKS_WITHOUT_A_QUESTION = ("pia-pages-with-user", "nn-leader-user-answers")  # they wait for the user in another way
EXIT_CODES = {"none_found": 0, "found": 1}

_LINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]|\[([^\[\]]+)\]\([^()\s]*\)")

Runner = Callable[..., subprocess.CompletedProcess]


def normalize_text(text: str) -> str:
    """The text without what may differ between a heading and a quote of it: links, kinds of quotes, case and spaces."""
    unlinked = _LINK_RE.sub(lambda link: link[1] or link[2], text)
    return " ".join(unlinked.translate(str.maketrans("“”‘’", "\"\"''")).casefold().split())


def find_question_headings(user_tasks_text: str) -> list[str]:
    lines = remove_suggestion_markers(user_tasks_text).split("\n")  # not splitlines: a heading can hold a soft line break
    return [heading for line in lines if line.startswith("### ") and (heading := normalize_text(line.removeprefix("### ")))]


def find_tasks_without_question(tasks: list[AgentTask], user_tasks_text: str) -> list[AgentTask]:
    waiting = [
        task
        for task in tasks
        if "user" in task.blocked_by
        and "event" not in task.blocked_by  # its question isn't ready yet
        and task.state not in AGENT_TASK_CLOSED_STATES
        and task.task_id not in TASKS_WITHOUT_A_QUESTION
    ]
    headings = find_question_headings(user_tasks_text)
    if waiting and not headings and "\n## " not in user_tasks_text:  # an empty list still has its two parts, each a level 2 heading
        raise ValueError(f"{USER_TASKS_TITLE} has no level 2 or 3 heading, so it can't be compared; if its form changed, change find_question_headings")
    return [task for task in waiting if not any(f'"{heading}"' in normalize_text(task.next_step) for heading in headings)]


def group_by_recipient(tasks: list[AgentTask], config: Path) -> dict[str, list[AgentTask]]:
    try:
        agents = read_nn_agents_config(config)["agents"]
    except (NnAgentsConfigError, KeyError) as error:
        raise ValueError(f"can't read the agents in {config}: {type(error).__name__}: {error}") from error
    by_recipient: dict[str, list[AgentTask]] = {}
    for task in tasks:
        by_recipient.setdefault(task.owner if task.owner in agents else FALLBACK_RECIPIENT, []).append(task)
    return by_recipient


def build_message(tasks: list[AgentTask]) -> str:
    return "\n".join(
        [
            f"These rows of {AGENT_TASKS_TITLE} wait for the user, but name no question that is on {USER_TASKS_TITLE} now, so the user may never be asked:",
            *(f"- {task.task_id} (owner: {task.owner}). Its next step: {task.next_step[:300]}" for task in tasks),
            "",
            "For each row of yours, do what fits:",
            f'- The question is on {USER_TASKS_TITLE}, or its heading changed: begin Next step with Question: "HEADING" on {USER_TASKS_TITLE}.',
            (
                f"- Nobody has asked the user yet: add the question to {USER_TASKS_TITLE} yourself, as section 5 of user_tasks_list_updating__runbook says, "
                "and then name its heading in the same way."
            ),
            "- The user has answered: take user out of #blocked_by, and do as they decided, once nothing else blocks the task.",
            "- The question isn't ready to be asked: put event in #blocked_by, and say in Next step what it waits for.",
            "If a row isn't yours, send this to its owner, or to nn-leader if it is unclaimed.",
        ]
    )


def run_agent_task_user_questions_check(home: Path, docs_account: str, run: Runner, now: datetime, dry_run: bool) -> dict[str, Any]:
    state = home / ".local" / "state" / "nn-agents"
    told_file = state / "maintenance_manager" / "agent_task_user_questions_told.json"
    nn_gdocs = home / ".local" / "share" / "nn-gdocs-venv" / "bin" / "nn-gdocs"
    tasks_text, user_tasks_text = (
        run_nn_gdocs(["read", title], account=docs_account, nn_gdocs=nn_gdocs, run=run)["text"] for title in (AGENT_TASKS_TITLE, USER_TASKS_TITLE)
    )
    found = find_tasks_without_question(parse_agent_tasks_table(tasks_text), user_tasks_text)
    found_ids = {task.task_id for task in found}
    told_before = read_reported_items(told_file, now, SEEN_KEEP)  # without the rows told more than SEEN_KEEP ago
    due = [task for task in found if task.task_id not in told_before]
    by_recipient = group_by_recipient(due, nn_agents_config_path(home)) if due else {}
    result: dict[str, Any] = {
        "output_state": "found" if found else "none_found",
        "dry_run": dry_run,
        "findings": [{"id": task.task_id, "owner": task.owner, "next_step": task.next_step} for task in found],
    }
    told: list[str] = []
    reasons: list[str] = []
    for recipient, tasks in {} if dry_run else by_recipient.items():
        outcome = run_send_named_agent_message(SENDER, recipient, build_message(tasks), run)
        if outcome.reached:
            told += [task.task_id for task in tasks]
        else:
            reasons.append(f"couldn't tell {recipient} about {', '.join(task.task_id for task in tasks)} ({outcome.problem}); the next run tries again")
    still_told = {task_id: when for task_id, when in told_before.items() if task_id in found_ids} | dict.fromkeys(told, now.isoformat(timespec="seconds"))
    file_changes = still_told != (json.loads(told_file.read_text(encoding="utf-8")) if told_file.exists() else {})
    if dry_run:
        planned = [f"tell {recipient} about {', '.join(task.task_id for task in tasks)}" for recipient, tasks in by_recipient.items()]
        planned += [f"update {told_file}"] if due or file_changes else []
        return result | {"changed": bool(planned), "planned_actions": planned}
    if file_changes:
        try:
            write_file_atomically(told_file, json.dumps(still_told, indent=1), 0o600)
        except OSError as error:  # after a send, the output must still say who was told
            file_changes = False
            reasons.append(f"couldn't write {told_file} ({type(error).__name__}: {error}), so the next run may tell the same rows again")
    result |= {"changed": bool(told) or file_changes, "told": told}
    return result | ({"output_state": "error", "reasons": reasons} if reasons else {})


def run_agent_task_user_questions_check_cli(
    argv: list[str] | None = None,
    home: Path | None = None,
    run: Runner = subprocess.run,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = ToolArgumentParser(
        tool_name=_TOOL_NAME,
        prog=f"uv run python -m nn.operations.maintenance.{_TOOL_NAME}",
        description=(
            f"Find the rows of {AGENT_TASKS_TITLE} that wait for the user but name no question that is on {USER_TASKS_TITLE}, and tell their owners, "
            f"each row at most once in {SEEN_KEEP.days} days. Exit 0 if there are none, 1 if there are any, 2 if it could not check or tell."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="only show what it finds and whom it would tell; send and write nothing")
    parser.add_argument("--docs-account", default="claude", help="the Google Docs account that reads (default claude)")
    args = parser.parse_args(argv)
    try:
        result = run_agent_task_user_questions_check(home or Path.home(), args.docs_account, run, now(), args.dry_run)
    except Exception as error:  # noqa: BLE001 - the required top-level catch: JSON error and exit 2
        result = {"output_state": "error", "dry_run": args.dry_run, "changed": False, "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(_TOOL_NAME, result, EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(f"{_TOOL_NAME}: Run the package instead: uv run python -m nn.operations.maintenance.{_TOOL_NAME}\n")
    sys.exit(2)
