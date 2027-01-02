"""The promises in section 16 of agent_systems__contract, through the function that it names, with a fake task list, GitHub and messenger."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nn.agent_systems.agent_tasks.due_agent_messages_send.due_agent_messages_send import DueAgentMessagesSendPaths, main, run_due_agent_messages_send
from nn.agent_systems.tests.nn_gdocs_read__common import without_mark_option

NOW = datetime(2027, 1, 3, 18, 0, tzinfo=UTC)  # 10:00 in Pacific time
COME = "2027-01-02"
TOMORROW = "2027-01-04"
TO_COME = "2027-02-01"
HEADER = ("ID", "Title", "Owner", "$task_progress", "#blocked_by", "NN_savings", "NN_cost", "Next step")
SEND = [sys.executable, "-m", "nn.agent_systems.named_agents.send_named_agent_message", "--from", "due_agent_messages_send", "--to"]

HANG = subprocess.TimeoutExpired("fake", 1)
EXIT_2 = (2, "", "it failed")
FAILURES = pytest.mark.parametrize("failure", [EXIT_2, HANG], ids=["exit 2", "hangs"])


def names(text: str, word: str) -> bool:
    """Whether word stands in text by itself, not as a part of a longer ID."""
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text) is not None


@dataclass
class Row:
    task_id: str
    blocked_by: str
    owner: str = "trial"
    state: str = "$agent_task_proposed"
    next_step: str = ""
    messages_before_change: int = 0  # how many messages had been sent when the cell got its present text

    def __post_init__(self):
        self.title = f"Title_{self.task_id.replace('-', '_')}"  # doesn't name the ID, as names() sees it
        self.next_step = self.next_step or f"Step_{self.task_id.replace('-', '_')}"

    def line(self) -> str:
        cells = [self.task_id, self.title, self.owner, self.state, self.blocked_by, "", "", self.next_step.replace("|", "\\|")]
        return f"| {' | '.join(cells)} |\n"


@dataclass
class Message:
    recipient: str
    text: str
    can_wait: bool = False


@dataclass
class Result:
    output: dict
    attempts: list[Message]  # every message that the run tried to send
    sent: list[Message]

    @property
    def state(self) -> tuple[str, int]:
        return self.output["output_state"], self.output["exit_code"]

    def rows(self, key: str) -> list[str]:
        return sorted(self.output[key])

    def warns_about(self, task_id: str) -> bool:
        return any(names(warning, task_id) for warning in self.output["warnings"])


@dataclass
class Machine:
    """The task list, GitHub and the messenger. A failure is an exception, or an exit code with stdout and stderr."""

    folder: Path
    rows: dict[str, Row] = field(default_factory=dict)
    pulls: dict[int, str | tuple | Exception] = field(default_factory=dict)  # open, merged, closed or a failure; GitHub doesn't know any other
    read_failure: tuple | Exception | None = None
    set_failure: tuple | Exception | None = None
    send_failures: dict[str, tuple | Exception] = field(default_factory=dict)  # by recipient
    while_sending: Callable[[], None] | None = None
    attempts: list[Message] = field(default_factory=list)
    sent: list[Message] = field(default_factory=list)

    def __post_init__(self):
        self.paths = DueAgentMessagesSendPaths(config=self.folder / "nn-agents.json", state_folder=self.folder / "state")
        agents = {name: {"github_account": "nn-claude"} for name in ("trial", "other", "third", "fourth", "agent_systems_manager")}
        self.paths.config.write_text(json.dumps({"folder_id": "FOLDER", "agent_tasks_id": "DOC", "agents": agents}))

    def add(self, *rows: Row) -> None:
        self.rows.update({row.task_id: row for row in rows})

    def cell(self, task_id: str) -> str:
        return self.rows[task_id].blocked_by

    def change_cell(self, task_id: str, text: str) -> None:
        """What somebody else does in the doc."""
        self.rows[task_id].blocked_by = text
        self.rows[task_id].messages_before_change = len(self.sent)

    def delete_row(self, task_id: str) -> None:
        """What somebody else does in the doc when the task is finished or dropped."""
        del self.rows[task_id]

    def date_log(self) -> list[dict]:
        file = self.paths.state_folder / "date_log.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []

    def saved_state(self) -> dict[str, bytes]:
        folder = self.paths.state_folder
        return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def runner(self, asked: list[str], *, dry_run: bool) -> Callable:
        """What replaces subprocess.run. It adds the number of each pull request that is asked for to asked."""

        def run(command, **options):
            command = [str(part) for part in command]
            program = Path(command[0]).name
            if program == "nn-gdocs" and without_mark_option(command[1:]) == ["--account", "claude", "read", "DOC", "--link_addresses"]:
                return self._answer(command, self.read_failure or (0, json.dumps({"text": self._text()}), ""))
            if program == "gh" and command[1] == "api" and (pull := re.fullmatch(r"repos/nedsnodes/NN/pulls/(\d+)", command[2])) and len(command) == 3:
                asked.append(pull[1])
                return self._answer(command, self._pull(int(pull[1])))
            if dry_run:
                pytest.fail(f"a dry run ran {command}")
            if command[: len(SEND)] == SEND and command[len(SEND) + 1 :] in ([], ["--can_wait"]):
                return self._answer(command, self._send(Message(command[len(SEND)], options["input"], can_wait="--can_wait" in command)))
            if program == "nn-gdocs" and command[1:-1] == ["--account", "claude", "doc_change_list_apply", "DOC", "--changes"]:
                return self._answer(command, self._set_cell(json.loads(Path(command[-1]).read_text())))
            return pytest.fail(f"a command that the contract doesn't name: {command}")

        return run

    def check(self, now: datetime = NOW, *, dry_run: bool = False) -> Result:
        """Runs the program once, and checks what every run must keep to."""
        attempts_before, sent_before, asked = len(self.attempts), len(self.sent), []
        output = run_due_agent_messages_send(self.paths, now, dry_run=dry_run, run=self.runner(asked, dry_run=dry_run))
        result = Result(output, self.attempts[attempts_before:], self.sent[sent_before:])
        assert len(asked) == len(set(asked)), "a pull request was asked for twice in a run"
        recipients = [message.recipient for message in result.attempts]
        assert len(recipients) == len(set(recipients)), "a recipient got two messages in a run"
        assert output["dry_run"] is dry_run and ("planned_actions" in output) <= dry_run
        assert (output["output_state"] == "error") == (output["exit_code"] == 2) and (output["reasons"] or output["exit_code"] == 0)
        if not dry_run:
            assert output["changed"] is bool(output["told"] or output["cleared"])
            assert output["output_state"] == "error" or result.state == (("told" if output["changed"] else "nothing_to_do"), 0)
        return result

    def _text(self) -> str:
        return f"How to read it.\n\n| {' | '.join(HEADER)} |\n|{' --- |' * len(HEADER)}\n{''.join(row.line() for row in self.rows.values())}\nThe end.\n"

    def _answer(self, command, answer) -> subprocess.CompletedProcess:
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(command, *answer)

    def _pull(self, number: int):
        pull = self.pulls.get(number, (1, "", "gh: Not Found (HTTP 404)"))
        if not isinstance(pull, str):
            return pull
        merged_at = "2027-01-03T01:00:00Z" if pull == "merged" else None
        return 0, json.dumps({"number": number, "state": "open" if pull == "open" else "closed", "merged_at": merged_at}), ""

    def _send(self, message: Message):
        self.attempts.append(message)
        if message.recipient in self.send_failures:
            return self.send_failures[message.recipient]
        self.sent.append(message)
        if self.while_sending:
            self.while_sending()
        return 0, "{}", ""

    def _set_cell(self, changes: list[dict]):
        [change] = changes
        assert change == {"op": "table_cell_set", "column": "#blocked_by", "text": "none", "row_key": change["row_key"], "expect": change["expect"]}
        if self.set_failure:
            return self.set_failure
        if change["row_key"] not in self.rows:
            return 1, json.dumps({"output_state": "refused", "changes": [{"status": "not_found", "reason": "no such row"}]}), ""
        row = self.rows[change["row_key"]]
        if change["expect"] != row.blocked_by:
            return 1, json.dumps({"output_state": "refused", "changes": [{"status": "expect_mismatch", "reason": "the cell holds another text"}]}), ""
        if not any(names(message.text, row.task_id) for message in self.sent[row.messages_before_change :]):
            pytest.fail(f"the cell of {row.task_id} was set before a message about what it holds was sent")
        row.blocked_by = "none"
        return 0, json.dumps({"output_state": "applied"}), ""


@pytest.fixture
def machine(tmp_path) -> Machine:
    return Machine(tmp_path)


def after(**time) -> datetime:
    return NOW + timedelta(**time)


# --- what is due, and the message


def test_each_owner_gets_one_message_with_all_its_due_rows_and_then_their_cells_are_none(machine):
    long_step = f"Run a | b, then {'read the next page and ' * 60}stop at the very end."
    machine.pulls = {700: "merged", 701: "closed", 702: "open"}
    machine.add(
        Row("waits-for-user", "user"),
        Row("first-due", "PR-700", next_step=long_step),
        Row("open-pull", "PR-702"),
        Row("second-due", f"{COME}, PR-701"),
        Row("later-date", TO_COME),
        Row("third-due", COME, owner="other"),
    )
    result = machine.check()
    assert result.state == ("told", 0)
    assert result.rows("due") == result.rows("told") == result.rows("cleared") == ["first-due", "second-due", "third-due"]
    texts = {message.recipient: message.text for message in result.sent}
    assert set(texts) == {"trial", "other"}
    for recipient, due in {"trial": ["first-due", "second-due"], "other": ["third-due"]}.items():
        assert [task_id for task_id in machine.rows if names(texts[recipient], task_id)] == due
        assert all(machine.rows[task_id].title in texts[recipient] and machine.rows[task_id].next_step in texts[recipient] for task_id in due)
    assert all(names(texts["trial"], entry) for entry in ("PR-700", COME, "PR-701")) and names(texts["other"], COME)
    cells = {task_id: row.blocked_by for task_id, row in machine.rows.items()}
    assert cells == {"waits-for-user": "user", "first-due": "none", "open-pull": "PR-702", "second-due": "none", "later-date": TO_COME, "third-due": "none"}

    again = machine.check(after(minutes=5))
    assert again.state == ("nothing_to_do", 0) and again.attempts == [] and again.output["due"] == []


def test_the_message_says_whether_the_pull_request_was_merged_or_closed_without_a_merge(tmp_path):
    said = {}
    for state in ("merged", "closed"):
        (tmp_path / state).mkdir()
        machine = Machine(tmp_path / state, pulls={700: state})
        machine.add(Row("waiting", "PR-700"))
        result = machine.check()
        assert result.state == ("told", 0) and result.output["due"] == result.output["told"] == result.output["cleared"] == ["waiting"]
        [message] = result.sent
        assert message.recipient == "trial"
        said[state] = " ".join(line for line in message.text.splitlines() if names(line, "PR-700"))
    assert "merged" in said["merged"] and "closed" not in said["merged"] and "closed" in said["closed"]


@pytest.mark.parametrize(
    ("entry", "comes_at"),
    [
        ("2027-01-02", datetime(2027, 1, 2, 17, 0, tzinfo=UTC)),
        ("2027-07-01", datetime(2027, 7, 1, 16, 0, tzinfo=UTC)),  # summer time
        ("2027-01-02T14:00", datetime(2027, 1, 2, 22, 0, tzinfo=UTC)),
        ("2026-05-01", None),
    ],
)
def test_a_date_comes_at_9_in_the_morning_or_at_its_time_in_pacific_time(machine, entry, comes_at):
    machine.add(Row("waiting", entry))
    if comes_at:
        early = machine.check(comes_at - timedelta(minutes=1))
        assert early.state == ("nothing_to_do", 0) and early.output["due"] == [] and early.attempts == [] and machine.cell("waiting") == entry
    result = machine.check(comes_at or NOW)
    assert result.state == ("told", 0) and result.output["due"] == result.output["told"] == result.output["cleared"] == ["waiting"]
    assert [message.recipient for message in result.sent] == ["trial"]


def test_a_row_is_due_only_if_it_is_open_and_nothing_else_in_its_cell_blocks_it(machine):
    machine.pulls = {700: "merged", 702: "open"}
    machine.add(
        Row("open-task", "none"),
        Row("broken-task", "none", state="$agent_task_started"),
        Row("done-task", COME, state="$agent_task_done"),
        Row("dropped-task", COME, state="$agent_task_dropped"),
        *(Row(f"kept-{number}", f"{COME}, {other}") for number, other in enumerate(["PR-702", TO_COME, "user", "event", "open-task", "broken-task"])),
        Row("kept-pulls-1", "PR-700, PR-702"),
        Row("kept-pulls-2", "PR-702, PR-700"),
        *(Row(f"without-a-date-{number}", blocked_by) for number, blocked_by in enumerate(["user", "event"])),
        Row("due-beside-done", f"{COME}, done-task"),
        Row("due-beside-gone", f"{COME}, gone-task"),
    )
    before = {task_id: row.blocked_by for task_id, row in machine.rows.items()}
    due = ["due-beside-done", "due-beside-gone"]
    result = machine.check()
    assert result.state == ("told", 0) and result.rows("due") == result.rows("told") == result.rows("cleared") == due
    [message] = result.sent
    assert not any(names(message.text, task_id) for task_id in machine.rows if task_id.startswith(("kept", "without", "dropped")))
    assert {task_id: row.blocked_by for task_id, row in machine.rows.items()} == before | dict.fromkeys(due, "none")

    machine.pulls[702] = "closed"  # now nothing blocks the rows that waited for it
    result = machine.check(after(minutes=5))
    assert result.state == ("told", 0) and result.rows("due") == result.rows("told") == result.rows("cleared") == ["kept-0", "kept-pulls-1", "kept-pulls-2"]


def test_a_row_that_waits_for_tasks_is_due_when_all_of_them_are_done_dropped_or_gone(machine):
    machine.add(
        Row("task-a", "none", state="$agent_task_done"),
        Row("task-b", "none", state="$agent_task_dropped"),
        Row("task-open", "none"),
        Row("task-broken", "none", state="$agent_task_started"),
    )
    waited_for = {"waits-1": ["task-a"], "waits-2": ["task-b"], "waits-3": ["task-c"], "waits-4": ["task-a", "task-c"]}  # task-c isn't in the table
    machine.add(Row("waits-1", "task-a"), Row("waits-2", "task-b"), Row("waits-3", "task-c"), Row("waits-4", "task-a, #task-c"))
    not_due = {"kept-1": "task-open", "kept-2": "task-open, task-a", "kept-3": "task-broken"}
    machine.add(*(Row(task_id, blocked_by) for task_id, blocked_by in not_due.items()))
    result = machine.check()
    assert result.state == ("told", 0) and result.rows("due") == result.rows("told") == result.rows("cleared") == list(waited_for)
    [message] = result.sent
    assert message.recipient == "trial" and not any(names(message.text, task_id) for task_id in not_due)
    said = {}
    for task_id, tasks in waited_for.items():
        row = machine.rows[task_id]
        assert names(message.text, task_id) and row.blocked_by == "none"
        said[task_id] = message.text.split(row.title)[1].split(row.next_step)[0]  # what stands between the row's title and its next step
        assert [task for task in ("task-a", "task-b", "task-c") if names(said[task_id], task)] == tasks
    assert names(said["waits-1"], "done") and not names(said["waits-1"], "dropped")
    assert names(said["waits-2"], "dropped") and not names(said["waits-2"], "done")
    assert all(names(message.text, word) for word in ("finished", "renamed", "mistyped"))
    assert not any(names(said[task_id], word) for task_id in ("waits-1", "waits-2") for word in ("renamed", "mistyped"))
    assert {task_id: machine.cell(task_id) for task_id in not_due} == not_due

    machine.delete_row("task-open")
    result = machine.check(after(minutes=5))
    assert result.state == ("told", 0) and result.rows("due") == result.rows("told") == result.rows("cleared") == ["kept-1", "kept-2"]
    assert [message.recipient for message in result.sent] == ["trial"] and machine.cell("kept-3") == "task-broken"


def test_rows_of_nn_leader_go_to_it_and_rows_without_a_known_owner_to_agent_systems_manager(machine):
    machine.add(Row("of-leader", COME, owner="nn-leader"), Row("of-nobody", COME, owner="unclaimed"), Row("of-manager", COME, owner="agent_systems_manager"))
    result = machine.check()
    assert result.state == ("told", 0) and result.rows("due") == result.rows("told") == result.rows("cleared") == sorted(machine.rows)
    sent = {message.recipient: message for message in result.sent}
    told = {recipient: (rows_named(machine, message), message.can_wait) for recipient, message in sent.items()}
    assert told == {"nn-leader": (["of-leader"], True), "agent_systems_manager": (["of-manager", "of-nobody"], False)}
    assert names(sent["agent_systems_manager"].text, "unclaimed")


# --- when something fails or somebody changes the cell


OTHER_STATUS = (1, json.dumps({"output_state": "refused", "changes": [{"status": "row_not_found", "reason": "no such row"}]}), "")
CONFLICT = (1, json.dumps({"output_state": "conflict", "reasons": ["others kept editing the table"]}), "")  # no failure, because the next run can set the cell


@pytest.mark.parametrize("failure", [EXIT_2, HANG, OTHER_STATUS, CONFLICT], ids=["exit 2", "hangs", "refused for another reason", "conflict"])
def test_a_row_whose_cell_cannot_be_set_gets_no_second_message_and_the_next_runs_try_the_cell_again(machine, failure):
    is_conflict = failure is CONFLICT
    machine.add(Row("first", COME), Row("second", "2027-01-03T11:08"))
    machine.set_failure = failure
    result = machine.check()
    assert result.state == (("told", 0) if is_conflict else ("error", 2)) and len(result.sent) == 1
    assert (result.output["due"], result.output["told"], result.output["cleared"]) == (["first"], ["first"], [])
    assert result.warns_about("first") or not is_conflict
    for minutes in (5, 65):  # also after the hour that follows a failed message
        result = machine.check(after(minutes=minutes))
        assert result.state == (("nothing_to_do", 0) if is_conflict else ("error", 2)) and result.attempts == []
        assert (result.output["due"], result.output["told"], result.output["cleared"]) == ([], [], [])
        assert (result.warns_about("first") or not is_conflict) and machine.cell("first") == COME

    machine.set_failure = None
    result = machine.check(after(minutes=70))
    assert result.state == ("told", 0) and (result.output["due"], result.output["told"]) == (["second"], ["second"])
    [message] = result.sent
    assert message.recipient == "trial" and names(message.text, "second") and not names(message.text, "first")
    assert result.rows("cleared") == ["first", "second"] and machine.cell("first") == machine.cell("second") == "none"


CHANGES = pytest.mark.parametrize(("new_text", "is_due"), [("user", False), (TOMORROW, False), ("2027-01-01", True)])


@CHANGES
def test_a_cell_that_somebody_changes_while_the_message_is_sent_is_left_alone_and_judged_afresh(machine, new_text, is_due):
    machine.add(Row("waiting", COME))
    machine.while_sending = lambda: machine.change_cell("waiting", new_text)
    result = machine.check()
    assert result.state == ("told", 0) and result.output["due"] == result.output["told"] == ["waiting"] and result.output["cleared"] == []
    assert machine.cell("waiting") == new_text and result.warns_about("waiting") and len(result.sent) == 1

    machine.while_sending = None
    result = machine.check(after(minutes=5))
    expected = ["waiting"] if is_due else []
    assert result.state == (("told", 0) if is_due else ("nothing_to_do", 0))
    assert result.output["due"] == result.output["told"] == result.output["cleared"] == expected
    assert [message.recipient for message in result.sent] == ["trial"] * len(expected)
    assert machine.cell("waiting") == ("none" if is_due else new_text)


@CHANGES
def test_a_cell_that_somebody_changes_after_it_could_not_be_set_is_never_overwritten_without_a_new_message(machine, new_text, is_due):
    machine.add(Row("waiting", COME))
    machine.set_failure = EXIT_2
    assert machine.check().state == ("error", 2)
    machine.set_failure = None
    machine.change_cell("waiting", new_text)
    results = [machine.check(after(minutes=minutes)) for minutes in (5, 10)]  # the fake fails the test if the cell is set without a new message
    assert all(result.output["exit_code"] == 0 for result in results)  # check() compares output_state with told and cleared
    due, told, cleared = ([task_id for result in results for task_id in result.output[key]] for key in ("due", "told", "cleared"))
    assert due == told == cleared == (["waiting"] if is_due else [])
    assert len(machine.sent) == (2 if is_due else 1) and machine.cell("waiting") == ("none" if is_due else new_text)


@pytest.mark.parametrize("while_sending", [True, False], ids=["while the message is sent", "between two runs"])
def test_a_row_that_somebody_deletes_before_its_cell_is_set_leaves_nothing_to_do(machine, while_sending):
    machine.add(Row("waiting", COME))
    if while_sending:
        machine.while_sending = lambda: machine.delete_row("waiting")
        result = machine.check()
        assert result.state == ("told", 0) and result.warns_about("waiting")
    else:
        machine.set_failure = EXIT_2
        result = machine.check()
        assert result.state == ("error", 2)
        machine.set_failure = None
        machine.delete_row("waiting")
    assert (result.output["due"], result.output["told"], result.output["cleared"]) == (["waiting"], ["waiting"], [])
    result = machine.check(after(minutes=5))
    assert result.state == ("nothing_to_do", 0) and result.attempts == [] and result.output["due"] == []


@FAILURES
def test_after_a_message_that_was_not_sent_that_recipient_gets_nothing_for_an_hour(machine, failure):
    machine.add(Row("row-a", COME), Row("row-b", COME), Row("row-c", "2027-01-03T10:30"), Row("of-other", COME, owner="other"))
    machine.send_failures = {"trial": failure}
    result = machine.check()
    assert result.state == ("error", 2) and result.rows("due") == ["of-other", "row-a", "row-b"]
    assert result.output["told"] == result.output["cleared"] == ["of-other"] and [message.recipient for message in result.sent] == ["other"]
    assert machine.cell("row-a") == machine.cell("row-b") == COME

    def check_that_it_waits(now, due):
        result = machine.check(now)
        assert result.state == ("nothing_to_do", 0) and result.attempts == [] and result.rows("due") == due
        assert result.output["told"] == result.output["cleared"] == [] and all(result.warns_about(task_id) for task_id in due)

    check_that_it_waits(after(minutes=59), ["row-a", "row-b", "row-c"])
    machine.change_cell("row-b", "user")

    def check_the_next_try(now) -> Result:
        result = machine.check(now)
        [message] = result.attempts
        assert message.recipient == "trial" and [task_id for task_id in machine.rows if names(message.text, task_id)] == ["row-a", "row-c"]
        assert result.rows("due") == ["row-a", "row-c"] and machine.cell("row-b") == "user"
        return result

    second_try = check_the_next_try(after(minutes=61))
    assert second_try.state == ("error", 2) and second_try.output["told"] == second_try.output["cleared"] == [] and machine.cell("row-a") == COME
    check_that_it_waits(after(minutes=61 + 59), ["row-a", "row-c"])

    machine.send_failures = {}
    third_try = check_the_next_try(after(minutes=61 + 61))
    assert third_try.state == ("told", 0) and third_try.rows("told") == third_try.rows("cleared") == ["row-a", "row-c"]


# --- entries that can't be right, and other bad rows


@pytest.mark.parametrize(("cell", "entry"), [("PR-9999", "PR-9999"), (f"{COME}, PR-9999", "PR-9999"), ("pr-700", "pr-700"), ("700", "700")])
def test_an_entry_that_cannot_be_right_is_told_once_for_each_content_of_the_cell(machine, cell, entry):
    machine.add(Row("mistyped", cell))

    def check_that_it_is_told(now, cell, entry):
        result = machine.check(now)
        assert result.state == ("told", 0) and (result.output["due"], result.output["told"], result.output["cleared"]) == ([], ["mistyped"], [])
        [message] = result.sent
        assert message.recipient == "trial" and names(message.text, "mistyped") and names(message.text, entry) and machine.cell("mistyped") == cell

    check_that_it_is_told(NOW, cell, entry)
    again = machine.check(after(minutes=5))
    assert again.state == ("nothing_to_do", 0) and again.attempts == [] and again.output["due"] == []
    machine.change_cell("mistyped", "PR-9998")
    check_that_it_is_told(after(minutes=10), "PR-9998", "PR-9998")


@FAILURES
def test_one_message_holds_the_due_rows_and_the_bad_entries_and_is_sent_again_after_an_hour_if_it_failed(machine, failure):
    machine.add(Row("mistyped", "PR-9999"), Row("due-row", COME), Row("closed-task", "pr-700", state="$agent_task_done"))
    machine.send_failures = {"trial": failure}
    result = machine.check()
    assert result.state == ("error", 2) and (result.output["due"], result.output["told"], result.output["cleared"]) == (["due-row"], [], [])
    assert machine.check(after(minutes=59)).attempts == []

    machine.send_failures = {}
    result = machine.check(after(minutes=61))
    assert result.state == ("told", 0) and result.output["due"] == result.output["cleared"] == ["due-row"] and result.rows("told") == ["due-row", "mistyped"]
    [message] = result.sent
    assert message.recipient == "trial" and [task_id for task_id in machine.rows if names(message.text, task_id)] == ["mistyped", "due-row"]
    assert machine.cell("mistyped") == "PR-9999" and machine.cell("closed-task") == "pr-700"


@pytest.mark.parametrize("failure", [(1, "", "gh: Bad Gateway (HTTP 502)"), HANG, (0, "<html>", "")], ids=["HTTP 502", "hangs", "not JSON"])
def test_a_pull_request_that_github_cannot_be_asked_about_waits_for_the_next_run(machine, failure):
    machine.add(Row("for-pull", "PR-700"), Row("for-date", COME))
    machine.pulls = {700: failure}
    result = machine.check()
    assert result.state == ("error", 2) and result.output["due"] == result.output["told"] == result.output["cleared"] == ["for-date"]
    [message] = result.sent
    assert names(message.text, "for-date") and not names(message.text, "for-pull") and machine.cell("for-pull") == "PR-700"

    machine.pulls = {700: "merged"}
    result = machine.check(after(minutes=5))
    assert result.state == ("told", 0) and result.output["due"] == result.output["told"] == result.output["cleared"] == ["for-pull"]
    assert [message.recipient for message in result.sent] == ["trial"]


@pytest.mark.parametrize("bad_cell", [{"state": "$agent_task_started"}, {"owner": ""}], ids=["$task_progress", "Owner"])
def test_a_row_that_breaks_another_rule_is_left_alone_with_a_warning(machine, bad_cell):
    machine.add(Row("bad-row", COME, **bad_cell), Row("due-row", COME))
    result = machine.check()
    assert result.state == ("told", 0) and result.output["due"] == result.output["told"] == result.output["cleared"] == ["due-row"]
    [message] = result.sent
    assert message.recipient == "trial" and not names(message.text, "bad-row")
    assert machine.cell("bad-row") == COME and result.warns_about("bad-row")


def damage_saved_state(machine: Machine) -> None:
    for path in machine.saved_state():
        (machine.paths.state_folder / path).write_bytes(b"\xff\xfe\x00 damaged")


@pytest.mark.parametrize(
    "break_it",
    [
        lambda machine: machine.paths.config.unlink(),
        lambda machine: setattr(machine, "read_failure", EXIT_2),
        lambda machine: setattr(machine, "read_failure", HANG),
        lambda machine: setattr(machine, "read_failure", (0, json.dumps({"text": "No table here.\n"}), "")),
        damage_saved_state,
    ],
    ids=["no config", "nn-gdocs exits 2", "nn-gdocs hangs", "no task table", "damaged state"],
)
def test_a_run_that_cannot_read_what_it_needs_is_an_error_and_changes_nothing(machine, break_it):
    machine.add(Row("told-before", COME), Row("due-later", "2027-01-03T10:03"))
    machine.set_failure = EXIT_2
    assert machine.check().output["told"] == ["told-before"] and machine.saved_state()
    machine.set_failure = None
    break_it(machine)
    before = machine.saved_state()
    result = machine.check(after(minutes=5))
    assert result.state == ("error", 2) and result.attempts == [] and result.output["told"] == result.output["cleared"] == []
    assert machine.saved_state() == before and (machine.cell("told-before"), machine.cell("due-later")) == (COME, "2027-01-03T10:03")


# --- --dry-run


def test_a_dry_run_says_what_a_real_run_would_do_and_changes_nothing(machine):
    """The fake fails the test if a dry run sends a message or sets a cell."""
    machine.add(Row("waiting", COME))

    def check_that_it_would_act(now, due):
        before = machine.saved_state()
        result = machine.check(now, dry_run=True)
        assert result.state == ("would_tell", 0) and result.output["changed"] is True
        assert (result.output["due"], result.output["told"], result.output["cleared"]) == (due, [], [])
        assert machine.saved_state() == before

    check_that_it_would_act(NOW, ["waiting"])
    machine.set_failure = EXIT_2
    assert len(machine.check().sent) == 1
    check_that_it_would_act(after(minutes=5), [])
    machine.set_failure = None
    assert machine.check(after(minutes=5)).output["cleared"] == ["waiting"]
    nothing = machine.check(after(minutes=10), dry_run=True)
    assert nothing.state == ("nothing_to_do", 0) and nothing.output["changed"] is False and nothing.output["planned_actions"] == []


def test_a_dry_run_plans_each_message_and_each_cell_that_the_real_run_then_sends_and_sets(machine):
    machine.add(Row("cell-only", COME, owner="other"), Row("waits-an-hour", COME, owner="third"))
    machine.set_failure, machine.send_failures = EXIT_2, {"third": EXIT_2}
    assert machine.check().output["told"] == ["cell-only"]
    machine.set_failure = None
    machine.add(Row("due-now", COME), Row("mistyped", "PR-9999", owner="fourth"), Row("not-due", TOMORROW, owner="agent_systems_manager"))

    actions = machine.check(after(minutes=5), dry_run=True).output["planned_actions"]
    about = {task_id: [action for action in actions if names(action, task_id)] for task_id in machine.rows}
    counts = {task_id: len(texts) for task_id, texts in about.items()}
    assert len(actions) == 4 and counts == {"due-now": 2, "cell-only": 1, "mistyped": 1, "waits-an-hour": 0, "not-due": 0}
    assert any(names(first, "trial") and names(second, "none") for first, second in (about["due-now"], about["due-now"][::-1]))
    assert names(about["mistyped"][0], "fourth") and names(about["cell-only"][0], "none")

    result = machine.check(after(minutes=5))
    sent = {message.recipient: [task_id for task_id in machine.rows if names(message.text, task_id)] for message in result.attempts}
    assert sent == {"trial": ["due-now"], "fourth": ["mistyped"]} and result.rows("cleared") == ["cell-only", "due-now"]


# --- dates without a reason


NIGHT = datetime(2027, 1, 4, 7, 30, tzinfo=UTC)  # 23:30 on 2027-01-03 in Pacific time, so tomorrow is 2027-01-04
MINUTE = timedelta(minutes=1)
REASON = "Date because: the limit resets then"


def rows_named(machine: Machine, message: Message) -> list[str]:
    return sorted(task_id for task_id in machine.rows if names(message.text, task_id))


def test_the_reason_of_each_new_date_later_than_tomorrow_is_asked_for_once(machine, tmp_path):
    machine.add(Row("old-date", "2027-01-13"))
    first = machine.check(NIGHT)
    assert first.state == ("nothing_to_do", 0) and first.attempts == [] and machine.date_log() == []

    machine.add(
        Row("one-date", "2027-01-05"),
        Row("two-dates", "2027-01-08, 2027-01-04, user"),
        Row("dated-tomorrow", "2027-01-04"),
        Row("has-its-reason", "2027-01-08", next_step="Look again, date because: the limit resets then"),
    )
    cells = {task_id: row.blocked_by for task_id, row in machine.rows.items()}
    result = machine.check(NIGHT + MINUTE)
    asked = ["one-date", "two-dates"]
    assert result.state == ("told", 0) and (result.output["due"], result.rows("told"), result.output["cleared"]) == ([], asked, [])
    [message] = result.sent
    assert message.recipient == "trial" and not message.can_wait and rows_named(machine, message) == asked
    assert all(machine.rows[task_id].title in message.text and machine.rows[task_id].next_step in message.text for task_id in asked)
    assert names(message.text, "2027-01-05") and names(message.text, "2027-01-08")
    again = machine.check(NIGHT + 2 * MINUTE)
    assert again.state == ("nothing_to_do", 0) and again.attempts == []
    assert {task_id: row.blocked_by for task_id, row in machine.rows.items()} == cells

    machine.add(
        Row("due-row", COME),
        Row("new-date", "2027-01-09"),
        Row("of-leader", "2027-01-09", owner="nn-leader"),
        Row("due-of-leader", COME, owner="nn-leader"),
        Row("of-nobody", "2027-01-09", owner="unclaimed"),
    )
    result = machine.check(NIGHT + 3 * MINUTE)
    due = ["due-of-leader", "due-row"]
    assert result.state == ("told", 0) and result.rows("due") == result.rows("cleared") == due
    assert result.rows("told") == sorted([*due, "new-date", "of-leader", "of-nobody"])
    sent = {message.recipient: (rows_named(machine, message), message.can_wait) for message in result.sent}
    assert sent == {
        "trial": (["due-row", "new-date"], False),
        "nn-leader": (["due-of-leader", "of-leader"], True),
        "agent_systems_manager": (["of-nobody"], False),
    }

    log = {line["row"]: line for line in machine.date_log()}
    dates = {"one-date": "2027-01-05", "two-dates": "2027-01-08", "has-its-reason": "2027-01-08"}
    dates |= dict.fromkeys(["new-date", "of-leader", "of-nobody"], "2027-01-09")
    assert len(machine.date_log()) == len(log) and {task_id: line["date"] for task_id, line in log.items()} == dates
    for task_id, line in log.items():
        row, has_reason = machine.rows[task_id], task_id == "has-its-reason"
        assert (line["owner"], line["next_step"], line["has_reason"], line["asked"]) == (row.owner, row.next_step, has_reason, not has_reason)
        assert line["times_moved_later"] == 0
    assert datetime.fromisoformat(log["one-date"]["at"]) == NIGHT + MINUTE

    (tmp_path / "no dates").mkdir()
    without_dates = Machine(tmp_path / "no dates")
    without_dates.add(Row("no-date", "user"))
    without_dates.check(NIGHT)
    without_dates.add(Row("one-date", "2027-01-05"))
    assert without_dates.check(NIGHT + MINUTE).output["told"] == ["one-date"]


def test_a_date_that_is_moved_later_for_the_second_time_is_asked_about_whatever_the_next_step_says(machine):
    """Every cell also holds user, so that no row comes due."""

    def move(now, **cells):
        """Changes these rows' dates. Returns the rows and the texts of the messages, and what the run adds to the log."""
        for task_id, date in cells.items():
            machine.change_cell(task_id.replace("_", "-"), f"{date}, user")
        lines_before = len(machine.date_log())
        result = machine.check(now)
        assert result.output["exit_code"] == 0 and result.output["due"] == result.output["cleared"] == []
        told = [task_id for message in result.sent for task_id in rows_named(machine, message)]
        assert result.rows("told") == sorted(told)
        added = [(line["row"], line["date"], line["times_moved_later"], line["asked"]) for line in machine.date_log()[lines_before:]]
        return told, " ".join(message.text for message in result.sent), sorted(added)

    machine.add(
        Row("moved-twice", "2027-01-10, user", next_step=REASON),
        Row("over-tomorrow", "2027-01-03T23:58, user", next_step=REASON),
        Row("came-between", "2027-01-03T23:58, user", next_step=REASON),
    )
    assert move(NIGHT) == ([], "", [])
    later_once = [("came-between", "2027-01-05", 1, False), ("moved-twice", "2027-01-12", 1, False)]
    assert move(NIGHT + MINUTE, moved_twice="2027-01-12", over_tomorrow="2027-01-04", came_between="2027-01-05") == ([], "", later_once)
    assert move(NIGHT + 2 * MINUTE, moved_twice="2027-01-12T15:00") == ([], "", [])
    assert move(NIGHT + 3 * MINUTE, moved_twice="2027-01-08") == ([], "", [("moved-twice", "2027-01-08", 1, False)])
    told, text, added = move(NIGHT + 4 * MINUTE, moved_twice="2027-01-20")
    assert told == ["moved-twice"] and added == [("moved-twice", "2027-01-20", 2, True)]
    assert all(date in text for date in ("2027-01-10", "2027-01-08"))  # the dates that later ones replaced
    told, text, added = move(NIGHT + 5 * MINUTE, over_tomorrow="2027-01-11")
    assert told == ["over-tomorrow"] and added == [("over-tomorrow", "2027-01-11", 2, True)]

    after_it_came = datetime(2027, 1, 5, 20, 0, tzinfo=UTC)
    assert move(after_it_came) == ([], "", [])
    assert move(after_it_came + MINUTE, came_between="2027-01-12") == ([], "", [("came-between", "2027-01-12", 0, False)])
    assert move(after_it_came + 2 * MINUTE, came_between="2027-01-14") == ([], "", [("came-between", "2027-01-14", 1, False)])


@pytest.mark.parametrize("gets_a_reason", [False, True], ids=["still no reason", "a reason meanwhile"])
def test_a_question_that_could_not_be_sent_waits_an_hour_and_is_then_judged_afresh(machine, gets_a_reason):
    machine.check(NIGHT)
    machine.add(Row("new-date", "2027-01-10"))
    machine.send_failures = {"trial": EXIT_2}
    result = machine.check(NIGHT + MINUTE)
    assert result.state == ("error", 2) and len(result.attempts) == 1 and result.output["told"] == [] and machine.date_log() == []

    machine.send_failures = {}
    result = machine.check(NIGHT + 60 * MINUTE)
    assert result.state == ("nothing_to_do", 0) and result.attempts == [] and result.output["due"] == [] and result.warns_about("new-date")
    if gets_a_reason:
        machine.rows["new-date"].next_step = REASON
    result = machine.check(NIGHT + 62 * MINUTE)
    assert result.output["exit_code"] == 0 and result.output["told"] == ([] if gets_a_reason else ["new-date"])
    assert [rows_named(machine, message) for message in result.sent] == ([] if gets_a_reason else [["new-date"]])
    [line] = machine.date_log()
    assert (line["row"], line["has_reason"], line["asked"]) == ("new-date", gets_a_reason, not gets_a_reason)


# --- the command


def test_the_command_prints_the_result_as_json_and_returns_the_exit_code(machine, capsys):
    machine.add(Row("waiting", "2020-01-02"))  # the command uses the real time

    def run_command(*arguments, dry_run=False) -> tuple:
        code = main(list(arguments), paths=machine.paths, run=machine.runner([], dry_run=dry_run))
        output = json.loads(capsys.readouterr().out)
        assert "exit_code" not in output and output["dry_run"] is dry_run
        return code, output["output_state"], output["due"], output["told"], output["cleared"]

    assert run_command("--dry-run", dry_run=True) == (0, "would_tell", ["waiting"], [], [])
    assert machine.attempts == [] and machine.cell("waiting") == "2020-01-02" and machine.saved_state() == {}
    assert run_command() == (0, "told", ["waiting"], ["waiting"], ["waiting"])
    assert [message.recipient for message in machine.sent] == ["trial"] and machine.cell("waiting") == "none"
    machine.paths.config.unlink()
    assert run_command()[:2] == (2, "error") and len(machine.attempts) == 1
