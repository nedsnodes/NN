"""Which dates in agent_tasks__list need a question to the row's owner: those without a reason, and those that were moved later again.

A helper of due_agent_messages_send. The promises are in agent_systems__contract, section 16, "Dates without a reason" and "The log of dates".
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nn.agent_systems.agent_tasks.agent_tasks_table__common import AgentTask, read_date_blocker
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.common.json_file__common import append_json_line
from nn.common.prompt_file__common import read_prompt_file

DATE_LOG_NAME = "date_log.jsonl"
DATE_QUESTION_PROMPT_FILE = Path(__file__).with_name("due_agent_messages_send_date_question__prompt.md")
REASON_MARK = "Date because:"
MOVES_WITHOUT_QUESTION = 1


@dataclass(frozen=True)
class NewDate:
    """A row's date that isn't recorded yet."""

    task: AgentTask
    dates: list[str]  # the new date, and before it those that it was moved later from, oldest first
    is_moved_later: bool
    is_worth_a_look: bool  # another day than the recorded date, and later than tomorrow

    @property
    def times_moved_later(self) -> int:
        return len(self.dates) - 1

    @property
    def has_reason(self) -> bool:
        return REASON_MARK.lower() in self.task.next_step.lower()

    @property
    def needs_question(self) -> bool:
        is_moved_again = self.is_moved_later and self.times_moved_later > MOVES_WITHOUT_QUESTION
        return self.is_worth_a_look and (is_moved_again or not self.has_reason)


def find_new_date(task: AgentTask, recorded: list[str], now: datetime) -> NewDate | None:
    """The date of the row if it isn't the recorded one. recorded: the dates of an earlier NewDate of this row, or none."""
    moments = {blocker: moment for blocker in task.blocked_by if (moment := read_date_blocker(blocker))}
    if not moments:
        return None
    date = max(moments, key=moments.__getitem__)
    if recorded and date == recorded[-1]:
        return None
    day = moments[date].date()
    is_worth_a_look = day > now.astimezone(PACIFIC).date() + timedelta(days=1)
    old_moment = read_date_blocker(recorded[-1]) if recorded else None
    if old_moment is None or old_moment <= now:  # once a date has come, the count of moves starts again
        return NewDate(task, [date], is_moved_later=False, is_worth_a_look=is_worth_a_look)
    is_moved_later = day > old_moment.date()
    dates = [*(recorded if is_moved_later else recorded[:-1]), date]
    return NewDate(task, dates, is_moved_later, is_worth_a_look and day != old_moment.date())


def build_date_question(questions: Iterable[NewDate], recipient: str) -> str:
    lines = []
    for question in questions:
        task = question.task
        owner = "" if task.owner == recipient else f" (owner: {task.owner})"
        moves = f" (moved later {question.times_moved_later} times; earlier dates: {', '.join(question.dates[:-1])})" if question.times_moved_later else ""
        lines += [f"- {task.task_id}{owner}: {task.title}", f"  Date: {question.dates[-1]}{moves}", f"  Next step: {task.next_step}"]
    return read_prompt_file(DATE_QUESTION_PROMPT_FILE, rows="\n".join(lines))


def log_new_date(state_folder: Path, new_date: NewDate, now: datetime, *, asked: bool) -> list[str]:
    """Add the date to the log; return a warning if that fails."""
    task = new_date.task
    record = {
        "at": now.isoformat(),
        "row": task.task_id,
        "owner": task.owner,
        "date": new_date.dates[-1],
        "has_reason": new_date.has_reason,
        "times_moved_later": new_date.times_moved_later,
        "asked": asked,
        "next_step": task.next_step,
    }
    try:
        append_json_line(state_folder / DATE_LOG_NAME, record)
    except OSError as error:
        return [f"{task.task_id}: its date couldn't be written to {state_folder / DATE_LOG_NAME}: {type(error).__name__}: {error}"]
    return []


if __name__ == "__main__":
    print("due_agent_messages_send: run it as: uv run --project ~/NN python -m nn.agent_systems.agent_tasks.due_agent_messages_send", file=sys.stderr)
    sys.exit(2)
