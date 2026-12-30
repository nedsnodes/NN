from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.agent_task_user_questions_check.agent_task_user_questions_check import run_agent_task_user_questions_check_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

SENDER_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"
TASKS = "agent_tasks__list"
QUESTIONS = "user_tasks__list"
HEADING = "Decide whether managers may read the tests"
ASKED = f'Question: "{HEADING}" on [[user_tasks__list]]. Then tell alpha'
UNASKED = "Waits for the user's yes"
NN_GDOCS = "/programs/nn-gdocs"  # where NN_GDOCS_BIN says that it is
ADDRESS = "https://docs.google.com/document/d/1abcDEF_-9/edit"
CONFIG = {"agents": {"alpha": {}, "beta": {}, "maintenance_manager": {}}, "mac_agents": ["agy"]}
TABLE_TOP = """Parent: [[agent_systems__AA]] · Owner: nn-leader

- #blocked_by: the IDs of the tasks this one waits on, or "none". Put user when the task waits on the user's answer.

| ID | Title | Owner | $task_progress | #blocked_by | NN_savings | NN_cost | Next step |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""


def _row(
    task_id: str = "read-tests", next_step: str = UNASKED, *, owner: str = "alpha", progress: str = "$agent_task_proposed", blocked_by: str = "user"
) -> str:
    return f"| {task_id} | A title | {owner} | {progress} | {blocked_by} | 300 | 20 | {next_step} |\n"


class Pages:
    """A temporary home folder, a clock, the two pages, and fakes for nn-gdocs and the message sender."""

    def __init__(self, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.home = home
        self.capsys = capsys
        self.now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
        self.state_file = home / ".local/state/nn-agents/maintenance_manager/agent_task_user_questions_told.json"
        self.config = home / ".config/nn-agents/nn-agents.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps(CONFIG))
        self.account = "claude"
        self.answers: dict[str, str | int | Exception] = {}  # what a read gives in place of the page: its stdout, its exit code or an error
        self.send_failures: dict[str, tuple[int, str] | Exception] = {}  # by receiver
        self.messages: dict[str, str] = {}  # of the last run, by receiver, received or not
        self.rows(_row())
        self.headings(HEADING)

    def rows(self, *rows: str) -> None:
        self.tasks = TABLE_TOP + "".join(rows)

    def headings(self, *headings: str) -> None:
        self.questions = "Parent: [[user_experience__AA]]\n\n## Needs You\n" + "".join(
            f"### {heading}\nRecommendation: yes.\nAnswer: \n" for heading in headings
        )

    def _run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert options.get("timeout") is not None, "a program that hangs would stop the job for good"
        if SENDER_MODULE in command:
            arguments = command[command.index(SENDER_MODULE) + 1 :]
            assert (arguments[0], arguments[1], arguments[2], len(arguments)) == ("--from", "agent-task-user-questions-check", "--to", 4)
            receiver = arguments[3]
            assert receiver not in self.messages, "each owner gets one message"
            self.messages[receiver] = options["input"]
            failure = self.send_failures.get(receiver, (0, json.dumps({"sent": [receiver]})))
            if isinstance(failure, Exception):
                raise failure
            return subprocess.CompletedProcess(command, failure[0], failure[1], "")
        page = next(word for word in command if word in (TASKS, QUESTIONS))
        marks = ["--pending_suggestions", "mark"]  # before or after the page
        reads = [[NN_GDOCS, "--account", self.account, "read", *words] for words in ([page, *marks], [*marks, page])]
        assert command in reads, "without the option, pending suggestions would be read as if they were accepted"
        answer = self.answers.get(page, json.dumps({"text": self.tasks if page == TASKS else self.questions}))
        if isinstance(answer, Exception):
            raise answer
        return subprocess.CompletedProcess(command, answer if isinstance(answer, int) else 0, "" if isinstance(answer, int) else answer, "")

    def run(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        self.messages = {}
        code = run_agent_task_user_questions_check_cli(list(arguments), home=self.home, run=self._run, now=lambda: self.now)
        return code, read_command_output("agent_task_user_questions_check", code, *self.capsys.readouterr())

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """A dry run and then a real one, whose facts are compared with what both said."""
        before = self.files()
        dry_code, dry = self.run("--dry-run", *arguments)
        assert (self.messages, self.files(), dry["dry_run"]) == ({}, before, True)
        code, output = self.run(*arguments)
        assert output["dry_run"] is False
        assert output["changed"] == (bool(output.get("told")) or self.files() != before)
        if not self.send_failures:
            fields = ("output_state", "changed", "findings")
            assert (dry_code, [dry.get(field) for field in fields]) == (code, [output.get(field) for field in fields])
        if code != 2:
            assert output["output_state"] == ("found" if output["findings"] else "none_found") and code == bool(output["findings"])
            assert "told" not in dry and "planned_actions" not in output
            self._assert_planned(dry["planned_actions"], output["told"], self.files() != before)
        return code, output

    def _assert_planned(self, plan: list[str], told: list[str], file_changed: bool) -> None:
        """The plan has one action for each message, which names its receiver and rows, and one for the state file if it changed."""
        assert len(plan) == len(self.messages) + file_changed
        assert any(str(self.state_file) in action for action in plan) == file_changed
        for receiver, text in self.messages.items():
            (action,) = [action for action in plan if receiver in action and str(self.state_file) not in action]
            assert [row for row in told if row in action] == [row for row in told if row in text]

    def found(self) -> list[str]:
        """The IDs of the rows without a question."""
        code, output = self.check()
        assert code in (0, 1)
        return sorted(finding["id"] for finding in output["findings"])

    def told(self) -> list[str]:
        """The IDs of the rows that a run tells its owners about."""
        return sorted(self.check()[1]["told"])

    def files(self) -> dict[str, bytes | None]:
        return {str(path): path.read_bytes() if path.is_file() else None for path in self.home.rglob("*") if path.is_file()}

    def assert_error(self, code: int, output: dict[str, Any], *named: str) -> None:
        assert (code, output["output_state"]) == (2, "error")
        assert output["reasons"] and all(isinstance(reason, str) for reason in output["reasons"])
        assert all(name in " ".join(output["reasons"]) for name in named)

    def assert_stopped(self, *named: str) -> None:
        """The run is an error that names these, tells nobody and leaves every file as it was."""
        before = self.files()
        code, output = self.check()
        self.assert_error(code, output, *named)
        assert output["changed"] is False and "findings" not in output and "told" not in output
        assert (self.messages, self.files()) == ({}, before)


@pytest.fixture
def pages(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> Pages:
    monkeypatch.setenv("NN_GDOCS_BIN", NN_GDOCS)
    return Pages(tmp_path, capsys)


# Which rows are checked


def test_a_row_without_its_question_is_found_and_its_owner_told(pages: Pages) -> None:
    pages.rows(_row(), _row("asked-row", ASKED))
    code, output = pages.check()
    assert (code, output["output_state"], output["told"]) == (1, "found", ["read-tests"])
    assert output["findings"] == [{"id": "read-tests", "owner": "alpha", "next_step": UNASKED}]
    assert list(pages.messages) == ["alpha"]
    assert all(name in pages.messages["alpha"] for name in ("read-tests", TASKS, QUESTIONS))
    assert "asked-row" not in pages.messages["alpha"]


def test_every_row_has_its_question(pages: Pages) -> None:
    pages.rows(_row(next_step=ASKED))
    code, output = pages.check()
    assert (code, output["output_state"], output["findings"], output["told"], output["changed"]) == (0, "none_found", [], [], False)
    assert pages.messages == {}


def test_only_open_rows_that_wait_for_the_user_alone_are_checked(pages: Pages) -> None:
    progress = ["proposed", "priced", "researched", "tested", "vetted", "done", "dropped"]
    waits = {"both-tasks": "other-task, user", "user-first": "user, other-task", "no-wait": "none", "task-only": "user-tests", "event-only": "event"}
    waits |= {"user-event": "user, event", "event-user": "event, other-task, user", "event-task": "user, event-tests"}
    pages.rows(*[_row(name, progress=f"$agent_task_{name}") for name in progress], *[_row(name, blocked_by=value) for name, value in waits.items()])
    assert pages.found() == sorted([*progress[:5], "both-tasks", "user-first", "event-task"])


def test_two_rows_wait_without_a_question_of_their_own(pages: Pages) -> None:
    pages.rows(_row("pia-pages-with-user"), _row("nn-leader-user-answers", owner="nn-leader"), _row("pia-pages-with-user-2"))
    assert pages.found() == ["pia-pages-with-user-2"]


# When a row has its question


@pytest.mark.parametrize(
    ("heading", "next_step"),
    [
        (HEADING, f'Tell beta "go ahead" first. Then see "{HEADING}", and wait'),
        (HEADING, f'"{HEADING}"'),
        (HEADING, f"Question: “{HEADING}” on the list"),
        (HEADING, f'Question: "{HEADING.upper()}"'),
        (HEADING, f'Question: "{HEADING.replace(" ", "  ")}"'),
        (HEADING.replace(" ", "  "), f'Question: "{HEADING}"'),
        ("Allow the user's three files", 'Question: "Allow the user’s three files"'),
        ("Allow the user’s three files", 'Question: "Allow the user\'s three files"'),
        ('Decide what "done" means', 'Question: "Decide what “done” means"'),
    ],
    ids=[
        "after another quote",
        "alone",
        "curly quotes",
        "upper case",
        "spaces in the row",
        "spaces in the heading",
        "curly apostrophe",
        "straight apostrophe",
        "quotes in the heading",
    ],
)
def test_the_quoted_heading_may_differ_in_form(pages: Pages, heading: str, next_step: str) -> None:
    pages.headings("Another question", heading)
    pages.rows(_row(next_step=next_step))
    assert pages.found() == []


PLAIN, SHORT_LINK, MARKDOWN_LINK = "python_tooling__HLD", "[[python_tooling__HLD]]", f"[python_tooling__HLD]({ADDRESS})"


@pytest.mark.parametrize(
    ("in_heading", "in_row"),
    [(PLAIN, SHORT_LINK), (SHORT_LINK, MARKDOWN_LINK), (MARKDOWN_LINK, PLAIN)],
    ids=["plain and short link", "short and Markdown link", "Markdown link and plain"],
)
def test_it_makes_no_difference_whether_a_doc_name_is_a_link(pages: Pages, in_heading: str, in_row: str) -> None:
    pages.headings(f"Accept the changes in {in_heading} today")
    pages.rows(
        _row(next_step=f'Question: "Accept the changes in {in_row} today"'),
        _row("other-doc", f'"Accept the changes in {in_row.replace("tooling", "testing")} today"'),
    )
    assert pages.found() == ["other-doc"]


@pytest.mark.parametrize(
    "next_step",
    [
        f"Question: {HEADING} on [[user_tasks__list]]",
        f"Question: '{HEADING}' on [[user_tasks__list]]",
        'Question: "Decide whether managers may read"',
        'Question: "Decide whether managers can read the tests"',
        f'Question: "{HEADING} and the code"',
        'Question: "A question that was answered"',
        "",
        'Question: ""',
        'Question: "Needs You"',
        'Question: "Recommendation: yes."',
        'Question: "A smaller heading"',
    ],
    ids=[
        "no quotes",
        "single quotes",
        "only its start",
        "another word",
        "more than it",
        "gone",
        "empty",
        "empty quotes",
        "level 2",
        "ordinary text",
        "level 4",
    ],
)
def test_anything_but_a_whole_quoted_level_3_heading_is_no_question(pages: Pages, next_step: str) -> None:
    pages.questions += "#### A smaller heading\n"
    pages.rows(_row(next_step=next_step))
    assert pages.found() == ["read-tests"]


def test_a_heading_with_a_soft_line_break_is_one_heading(pages: Pages) -> None:
    pages.headings("Decide whether managers\vmay read the tests")
    pages.rows(_row("whole", ASKED), _row("first-line", 'Question: "Decide whether managers"'))
    assert pages.found() == ["first-line"]


def test_a_page_without_any_question_is_no_error(pages: Pages) -> None:
    pages.questions = f"## Needs You\n## When Convenient\n#### {HEADING}\n###{HEADING}\n"
    pages.rows(_row("first-row", ASKED), _row("second-row"))
    assert pages.told() == ["first-row", "second-row"]


def test_a_page_without_headings_of_level_2_or_3_is_an_error(pages: Pages) -> None:
    pages.questions = f"# Questions\n#### {HEADING}\n###{HEADING}\n"
    pages.rows(_row(next_step=ASKED), _row("second"))
    pages.assert_stopped(QUESTIONS)


def test_without_rows_to_check_the_questions_may_have_no_heading(pages: Pages) -> None:
    pages.questions = "Nothing.\n"
    pages.rows(_row("pia-pages-with-user"), _row(blocked_by="user, event"))
    assert pages.found() == []


@pytest.mark.parametrize(
    ("line", "counts"),
    [
        (f"### [+SUGGESTED_INS:{HEADING}]", False),
        (f"[+SUGGESTED_INS:### {HEADING}]", False),
        (f"### [-SUGGESTED_DEL:{HEADING}]", True),
        ("### Decide whether [-SUGGESTED_DEL:managers][+SUGGESTED_INS:coders] may read the tests", True),
        ("### Decide whether managers may read[+SUGGESTED_INS: all] the[-SUGGESTED_DEL: tests]", True),
        ("### Decide whether [+SUGGESTED_INS:managers][-SUGGESTED_DEL:coders] may read the tests", False),
    ],
    ids=["suggested", "suggested with its marks", "suggested to go", "a word replaced", "a word added and one to go", "only right once accepted"],
)
def test_a_heading_counts_as_it_stands_without_suggestions(pages: Pages, line: str, counts: bool) -> None:
    pages.questions += f"{line}\n"
    pages.questions = pages.questions.replace(f"### {HEADING}\n", "### Another question\n", 1)
    pages.rows(_row(next_step=ASKED))
    assert pages.found() == ([] if counts else ["read-tests"])


# What can't be read


def test_a_page_without_the_table_is_an_error(pages: Pages) -> None:
    pages.tasks = "Parent: [[agent_systems__AA]]\n\nThe table has moved.\n"
    pages.assert_stopped()


def test_a_row_with_an_unknown_progress_is_named(pages: Pages) -> None:
    pages.rows(_row(), _row("broken-row", progress="$agent_task_started"))
    pages.assert_stopped("broken-row")


@pytest.mark.parametrize("bad_row", [_row("broken-row", "one | two"), "| broken-row | A title | alpha |\n"], ids=["too many", "too few"])
def test_a_row_with_a_wrong_number_of_cells_is_named_by_its_line(pages: Pages, bad_row: str) -> None:
    pages.rows(_row(), bad_row, _row("third-row"))
    pages.assert_stopped(str(pages.tasks.splitlines().index(bad_row.strip()) + 1))


@pytest.mark.parametrize(
    ("page", "answer"),
    [
        (TASKS, 1),
        (QUESTIONS, OSError("no such program")),
        (TASKS, subprocess.TimeoutExpired("nn-gdocs", 60)),
        (QUESTIONS, "not JSON"),
        (TASKS, "[]"),
        (QUESTIONS, "{}"),
    ],
    ids=["exit 1", "missing program", "hangs", "not JSON", "a list", "no text"],
)
def test_a_page_that_cannot_be_read_stops_the_run(pages: Pages, page: str, answer: str | int | Exception) -> None:
    pages.answers[page] = answer
    pages.assert_stopped()


@pytest.mark.parametrize("state", [b"[]", b"null", b"{oops", b"", b"\xff\xfe"], ids=["a list", "null", "not JSON", "empty", "bad bytes"])
def test_a_broken_state_file_is_named_and_kept(pages: Pages, state: bytes) -> None:
    pages.state_file.parent.mkdir(parents=True)
    pages.state_file.write_bytes(state)
    pages.assert_stopped(pages.state_file.name)


@pytest.mark.parametrize("config", [None, "{oops", "{}"], ids=["missing", "not JSON", "no agents"])
def test_an_unusable_config_is_named_when_a_row_is_due(pages: Pages, config: str | None) -> None:
    pages.config.unlink()
    if config is not None:
        pages.config.write_text(config)
    pages.assert_stopped(pages.config.name)


@pytest.mark.parametrize("next_step", [ASKED, UNASKED], ids=["none found", "told before"])
def test_the_config_is_read_only_when_a_row_is_due(pages: Pages, next_step: str) -> None:
    pages.rows(_row(next_step=next_step))
    pages.run()
    pages.config.unlink()
    assert pages.check()[0] == (0 if next_step == ASKED else 1)


# Who is told


def test_each_owner_gets_one_message_with_its_own_rows(pages: Pages) -> None:
    pages.rows(_row("first-row"), _row("second-row", owner="beta"), _row("third-row"), _row("asked-row", ASKED))
    assert pages.told() == ["first-row", "second-row", "third-row"]
    named = {owner: [name for name in ("first-row", "second-row", "third-row", "asked-row") if name in text] for owner, text in pages.messages.items()}
    assert named == {"alpha": ["first-row", "third-row"], "beta": ["second-row"]}


def test_rows_of_owners_that_are_not_agents_go_to_maintenance_manager(pages: Pages) -> None:
    owners = {"row-one": "nn-leader", "row-two": "unclaimed", "row-three": "agy", "row-four": "maintenance_manager"}
    pages.rows(*[_row(name, owner=owner) for name, owner in owners.items()], _row("row-five"))
    assert pages.told() == sorted([*owners, "row-five"])
    assert sorted(pages.messages) == ["alpha", "maintenance_manager"]
    message = pages.messages["maintenance_manager"]
    assert "row-five" not in message
    for name in ("row-one", "row-two", "row-three"):
        assert name in message and owners[name] in message
    assert "row-four" in message


@pytest.mark.parametrize(
    "parts",
    [
        ("is on user_tasks__list", "heading changed", 'Next step with Question: "HEADING"'),
        ("Nobody has asked", "add the question to user_tasks__list yourself", "section 5 of user_tasks_list_updating__runbook", "name its heading"),
        ("The user has answered", "take user out of #blocked_by", "do as they decided", "nothing else blocks"),
        ("isn't ready", "put event in #blocked_by"),
        ("isn't yours", "send this to its owner", "to nn-leader if it is unclaimed"),
    ],
    ids=["question listed", "nobody asked", "answered", "not ready", "not the receiver's"],
)
def test_a_message_says_what_to_do_in_each_case(pages: Pages, parts: tuple[str, ...]) -> None:
    pages.rows(_row(), _row("nobodys-row", owner="unclaimed"))
    pages.told()
    assert sorted(pages.messages) == ["alpha", "maintenance_manager"]
    for text in pages.messages.values():
        assert any(all(part in line for part in parts) for line in text.splitlines())


# When a row is due


def test_a_row_is_told_again_after_7_days(pages: Pages) -> None:
    start = pages.now
    assert pages.told() == ["read-tests"]
    assert "read-tests" in json.loads(pages.state_file.read_text())
    pages.now = start + timedelta(days=7, seconds=-1)
    code, output = pages.check()
    assert (code, output["output_state"], output["told"], output["changed"], pages.messages) == (1, "found", [], False, {})
    pages.now = start + timedelta(days=7, seconds=1)
    assert pages.told() == ["read-tests"]
    pages.now += timedelta(days=6)
    assert pages.told() == []
    pages.now += timedelta(days=100)
    assert pages.told() == ["read-tests"]


def test_a_message_names_only_the_rows_that_are_due(pages: Pages) -> None:
    pages.rows(_row("old-row"))
    pages.told()
    pages.now += timedelta(days=3)
    pages.rows(_row("old-row"), _row("new-row"))
    code, output = pages.check()
    assert (code, output["told"], sorted(finding["id"] for finding in output["findings"])) == (1, ["new-row"], ["new-row", "old-row"])
    assert "new-row" in pages.messages["alpha"] and "old-row" not in pages.messages["alpha"]
    pages.now += timedelta(days=5)
    assert pages.told() == ["old-row"]


@pytest.mark.parametrize(
    "row",
    [_row(next_step=ASKED), _row("another", ASKED), _row(blocked_by="user, event"), _row(progress="$agent_task_dropped")],
    ids=["in order", "gone", "event added", "dropped"],
)
def test_a_row_that_a_run_did_not_find_is_told_at_once_when_it_returns(pages: Pages, row: str) -> None:
    pages.told()
    pages.now += timedelta(days=1)
    pages.rows(row)
    code, output = pages.check()
    assert (code, output["changed"], pages.messages) == (0, True, {})
    assert "read-tests" not in json.loads(pages.state_file.read_text())
    pages.rows(_row())
    assert pages.told() == ["read-tests"]


def test_a_failed_read_forgets_no_row(pages: Pages) -> None:
    pages.told()
    pages.answers[TASKS] = 1
    pages.assert_stopped()
    pages.answers.clear()
    assert pages.told() == []


# What can't be sent or written


@pytest.mark.parametrize(
    "failure",
    [
        (1, json.dumps({"sent": [], "refused": {"alpha": "no"}, "unknown": {}})),
        (2, "not JSON"),
        OSError("no such program"),
        subprocess.TimeoutExpired("send", 60),
    ],
    ids=["refused", "not JSON", "missing program", "hangs"],
)
def test_a_failed_message_stops_no_other_and_is_sent_again(pages: Pages, failure: tuple[int, str] | Exception) -> None:
    pages.rows(_row(), _row("beta-row", owner="beta"))
    pages.send_failures = {"alpha": failure}
    code, output = pages.check()
    pages.assert_error(code, output, "alpha")
    assert (sorted(pages.messages), output["told"], output["changed"]) == (["alpha", "beta"], ["beta-row"], True)
    assert {finding["id"] for finding in output["findings"]} == {"read-tests", "beta-row"}
    pages.send_failures = {}
    pages.now += timedelta(days=1)
    assert (pages.told(), list(pages.messages)) == (["read-tests"], ["alpha"])


def test_a_state_file_that_cannot_be_written_is_an_error(pages: Pages) -> None:
    folder = pages.state_file.parent
    folder.mkdir(parents=True)
    folder.chmod(0o500)
    try:
        code, output = pages.run()
    finally:
        folder.chmod(0o700)
    pages.assert_error(code, output, str(folder))
    assert (output["told"], output["changed"], list(pages.messages)) == (["read-tests"], True, ["alpha"])


def test_the_docs_account_is_passed_on(pages: Pages) -> None:
    pages.account = "agy"
    assert pages.check("--docs-account", "agy")[0] == 1
