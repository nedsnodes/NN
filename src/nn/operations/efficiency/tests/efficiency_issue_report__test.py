"""Tests of efficiency_issue_report, from efficiency__contract, section 7."""

import gzip
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.common.claude_api_price__common import price_turn
from nn.operations.efficiency.efficiency_issue_report import run_efficiency_issue_report_cli
from nn.operations.efficiency.tests.use_summary_fakes__common import (
    MODEL,
    FakeRun,
    JSONObject,
    Machine,
    loaded_doc,
    mini_agent_run,
    price_of_text,
    read_doc,
    requests,
    set_nn_gdocs,
    tool_call,
)

ISSUES_FILE = ".local/state/efficiency_issue_report/issues.json"
PROGRAM_RUNS = ".local/state/NN_logs/tools/program_runs"
MINI_AGENT_RUNS = ".local/state/NN_logs/agent_systems/mini_agent_runs"
MONDAY, TUESDAY, WEDNESDAY, THURSDAY, FRIDAY, SATURDAY, SUNDAY = (date(2026, 12, day) for day in range(7, 14))
NEXT_MONDAY, NEXT_TUESDAY = date(2026, 12, 14), date(2026, 12, 15)
BROKEN = "fails/nn.tools.broken"


@dataclass
class IssueMachine(Machine):
    """A Machine with a log of program runs, on which the issue report runs."""

    capsys: pytest.CaptureFixture[str]
    run: FakeRun = field(default_factory=lambda: FakeRun([]))
    program_runs: int = 0

    def __post_init__(self) -> None:
        super().__post_init__()
        (self.home / ".claude/projects").mkdir(parents=True)

    def append(self, path: Path, line: JSONObject) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as file:
            file.write(json.dumps(line) + "\n")

    def add_program_runs(
        self,
        day: date,
        program: str,
        count: int = 1,
        *,
        exit_code: int = 0,
        cpu_seconds: float = 0.01,
        cpu_seconds_of_children: float = 0.0,
        checkout: str = "/home/someone/NN",
        started_by: str = "tools_manager",
        begins: str = "10:00:00",
        ends_at: str | None = None,
        has_end: bool = True,
    ) -> None:
        begins_at = f"{day}T{begins}Z"
        ends_at = ends_at or begins_at
        for _ in range(count):
            self.program_runs += 1
            run = f"run-{self.program_runs}"
            start = {"at": begins_at, "run": run, "program": program, "arguments": [], "started_by": started_by, "checkout": checkout}
            self.append(self.home / PROGRAM_RUNS / f"{day}.jsonl", start)
            if has_end:
                figures = {"seconds": 1.0, "cpu_seconds": cpu_seconds, "cpu_seconds_of_children": cpu_seconds_of_children, "exit_code": exit_code}
                self.append(self.home / PROGRAM_RUNS / f"{ends_at[:10]}.jsonl", {"at": ends_at, "run": run, **figures})

    def add_failures(self, day: date, name: str, failed: int, runs: int) -> None:
        """name is that of the issue, such as fails/nn.tools.broken."""
        program = name.removeprefix("fails/")
        self.add_program_runs(day, program, failed, exit_code=2)
        self.add_program_runs(day, program, runs - failed)

    def add_quiet_days(self, *days: date) -> None:
        for day in days:
            self.add_program_runs(day, "nn.tools.quiet")

    def add_mini_agent_cost(self, day: date, kind: str, dollars: float) -> None:
        line = {**mini_agent_run(kind, "run_cold_read"), "at": f"{day}T10:00:00.000Z", "cost_usd": dollars}
        self.append(self.home / MINI_AGENT_RUNS / f"{day}.jsonl", line)

    def report(self, today: date, *argv: str) -> tuple[int, JSONObject]:
        exit_code = run_efficiency_issue_report_cli(
            argv=list(argv), home=self.home, checkout=self.checkout, gate_logs=self.gate_logs, run=self.run, today=today
        )
        return exit_code, json.loads(self.capsys.readouterr().out)

    def send(self, today: date) -> list[str]:
        """Runs it with --send, which must succeed, and returns the issues that it reported."""
        exit_code, printed = self.report(today, "--send")
        assert exit_code == 0, printed
        return sorted(printed["reported"])

    def set_state(self, today: date, name: str, state: str, reason: str = "") -> None:
        exit_code, printed = self.report(today, "--set", name, state, *(["--reason", reason] if reason else []))
        assert (exit_code, printed["output_state"]) == (0, "set")

    @property
    def issues_file(self) -> Path:
        return self.home / ISSUES_FILE

    def issues(self) -> dict[str, JSONObject]:
        return json.loads(self.issues_file.read_text())["issues"]

    def other_files(self) -> dict[Path, bytes]:
        return {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file() and path != self.issues_file}


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> IssueMachine:
    set_nn_gdocs(tmp_path, monkeypatch)
    return IssueMachine(tmp_path, capsys)


def test_an_ordinary_run_reports_the_issues_of_yesterday_once_and_changes_only_its_own_file(machine: IssueMachine) -> None:
    machine.add_failures(MONDAY, "fails/nn.tools.broken_before", 10, 10)
    for day in (TUESDAY, WEDNESDAY):
        machine.add_failures(day, BROKEN, 10, 100)
        machine.add_program_runs(day, "nn.tools.slow", 2, cpu_seconds=3000)
        for _ in range(2):
            machine.add_mini_agent_cost(day, "cold_reader", 6.0)
    machine.add_quiet_days(THURSDAY)
    names = ["cpu/nn.tools.slow", BROKEN, "price/mini_agent/cold_reader"]
    before = machine.other_files()

    exit_code, printed = machine.report(WEDNESDAY, "--send")

    assert (exit_code, printed["output_state"], printed["days"]) == (0, "checked", [str(TUESDAY)])
    assert sorted(printed["reported"]) == names
    [(command, text)] = machine.run.sent
    assert command[command.index("--to") + 1] == "efficiency_manager"
    assert command[command.index("--from") + 1] == "efficiency-issue-report"
    assert "--set" in text
    issues = machine.issues()
    assert sorted(issues) == names
    for name, issue in issues.items():
        assert name in text
        assert issue["state"] in text
        assert issue["what"] in text
        assert (issue["state"], issue["first_day"], issue["last_day"]) == ("new", str(TUESDAY), str(TUESDAY))
    figures = {name: (issue["noted"], issue["noted_total"]) for name, issue in issues.items()}
    assert figures == {
        "cpu/nn.tools.slow": (pytest.approx(3000), pytest.approx(6000)),
        BROKEN: (pytest.approx(0.1), 10),
        "price/mini_agent/cold_reader": (pytest.approx(6.0), pytest.approx(12.0)),
    }
    for name, numbers in {"cpu/nn.tools.slow": ("2",), BROKEN: ("100", "10"), "price/mini_agent/cold_reader": ("2", "12", "6")}.items():
        for number in numbers:
            assert re.search(rf"\b{number}\b", issues[name]["what"]), (name, number)
    assert machine.other_files() == before

    exit_code, printed = machine.report(WEDNESDAY, "--send")
    assert (exit_code, printed["output_state"]) == (0, "nothing_due")
    for today in (THURSDAY, FRIDAY):  # the same figures again, and a day without an issue
        exit_code, printed = machine.report(today, "--send")
        assert (exit_code, printed["output_state"], printed["reported"]) == (0, "checked", [])
    assert len(machine.run.sent) == 1


def test_an_issue_is_what_reaches_a_limit_and_not_what_is_just_below_it(machine: IssueMachine) -> None:
    machine.add_failures(TUESDAY, "fails/at_the_share", 5, 100)
    machine.add_failures(TUESDAY, "fails/below_the_share", 5, 101)
    machine.add_failures(TUESDAY, "fails/too_few", 4, 4)
    machine.add_failures(TUESDAY, "fails/at_the_number", 50, 2000)
    machine.add_failures(TUESDAY, "fails/below_the_number", 49, 2000)
    machine.add_program_runs(TUESDAY, "exit_code_1", 60, exit_code=1)
    machine.add_program_runs(TUESDAY, "at_an_hour", 2, cpu_seconds=1000, cpu_seconds_of_children=800)
    machine.add_program_runs(TUESDAY, "below_an_hour", cpu_seconds=2000, cpu_seconds_of_children=1599)
    machine.add_mini_agent_cost(TUESDAY, "at_ten_dollars", 10.0)
    machine.add_mini_agent_cost(TUESDAY, "below_ten_dollars", 9.99)
    at = f"{TUESDAY}T10:00:00.000Z"
    text = "x" * characters_that_cost(9.0)
    machine.add_transcript("tools_manager", "s1", [*read_doc("dear_only_later__AA", text, at=at), *requests("later", 60, at=at)])
    machine.run = FakeRun(["dear_only_later__AA"])

    assert machine.send(WEDNESDAY) == ["cpu/at_an_hour", "fails/at_the_number", "fails/at_the_share", "price/mini_agent/at_ten_dollars"]


def characters_that_cost(dollars: float) -> int:
    return round(dollars / price_of_text(1_000_000) * 1_000_000) * 4


def test_without_send_it_shows_the_message_but_sends_and_saves_nothing(machine: IssueMachine) -> None:
    machine.add_failures(MONDAY, BROKEN, 10, 100)
    machine.add_failures(TUESDAY, "fails/also_broken", 10, 100)

    for today, name in ((TUESDAY, BROKEN), (WEDNESDAY, "fails/also_broken")):
        saved = machine.issues_file.read_bytes() if machine.issues_file.exists() else None
        sent = len(machine.run.sent)
        exit_code, printed = machine.report(today)
        assert (exit_code, printed["output_state"], printed["reported"]) == (0, "checked", [name])
        assert name in printed["message"]
        assert len(machine.run.sent) == sent
        assert (machine.issues_file.read_bytes() if machine.issues_file.exists() else None) == saved
        assert machine.send(today) == [name]


def test_after_a_send_that_surely_failed_the_next_run_checks_the_same_days_again_also_after_the_very_first_run(machine: IssueMachine) -> None:
    machine.add_failures(MONDAY, BROKEN, 10, 100)
    machine.add_failures(TUESDAY, "fails/also_broken", 10, 100)
    machine.run.send_exit_code = 1

    exit_code, printed = machine.report(TUESDAY, "--send")
    assert (exit_code, printed["output_state"]) == (1, "not_sent")
    assert machine.issues() == {}
    saved = machine.issues_file.read_bytes()
    exit_code, printed = machine.report(WEDNESDAY, "--send")
    assert (exit_code, printed["output_state"]) == (1, "not_sent")
    assert machine.issues_file.read_bytes() == saved

    machine.run.send_exit_code = 0
    exit_code, printed = machine.report(WEDNESDAY, "--send")
    assert (exit_code, printed["days"]) == (0, [str(MONDAY), str(TUESDAY)])
    assert sorted(printed["reported"]) == ["fails/also_broken", BROKEN]


def test_the_day_of_a_very_first_run_that_ended_with_an_error_stays_due(machine: IssueMachine) -> None:
    machine.add_failures(MONDAY, BROKEN, 10, 100)
    machine.add_quiet_days(TUESDAY)
    machine.run.list_exit_code = 2
    exit_code, printed = machine.report(TUESDAY, "--send")
    assert (exit_code, printed["output_state"]) == (2, "error")

    machine.run.list_exit_code = 0
    exit_code, printed = machine.report(WEDNESDAY, "--send")
    assert (exit_code, printed["days"], printed["reported"]) == (0, [str(MONDAY), str(TUESDAY)], [BROKEN])


def test_a_message_that_may_have_arrived_is_not_sent_again(machine: IssueMachine) -> None:
    machine.add_failures(MONDAY, BROKEN, 10, 100)
    machine.add_quiet_days(TUESDAY)
    machine.run.send_exit_code = 2

    exit_code, printed = machine.report(TUESDAY, "--send")

    assert (exit_code, printed["output_state"], printed["reported"]) == (2, "send_unknown", [BROKEN])
    machine.run.send_exit_code = 0
    assert machine.send(WEDNESDAY) == []
    assert len(machine.run.sent) == 1


@pytest.mark.parametrize("failed_later", [10, 40], ids=["as bad as before", "clearly worse"])
def test_a_fixed_issue_comes_back_only_because_of_a_day_after_it_was_fixed(machine: IssueMachine, failed_later: int) -> None:
    for day, failed in ((MONDAY, 10), (TUESDAY, 10), (WEDNESDAY, 10), (THURSDAY, failed_later), (FRIDAY, failed_later)):
        machine.add_failures(day, BROKEN, failed, 100)
    assert machine.send(TUESDAY) == [BROKEN]
    machine.set_state(WEDNESDAY, BROKEN, "fixed")

    for today in (WEDNESDAY, THURSDAY):
        assert machine.send(today) == []
        assert machine.issues()[BROKEN]["state"] == "fixed"
    assert len(machine.run.sent) == 1

    assert machine.send(FRIDAY) == [BROKEN]
    assert machine.issues()[BROKEN]["state"] == "new"
    assert machine.send(SATURDAY) == []
    assert len(machine.run.sent) == 2


@pytest.mark.parametrize("state", ["new", "in_work", "accepted"])
def test_an_open_issue_is_reported_again_only_when_it_got_clearly_worse_than_last_reported(machine: IssueMachine, state: str) -> None:
    machine.add_failures(MONDAY, BROKEN, 25, 200)
    assert machine.send(TUESDAY) == [BROKEN]
    reason = "" if state == "new" else "row-of-the-task"
    if state != "new":
        machine.set_state(TUESDAY, BROKEN, state, reason)
    days = [  # shares that a float holds exactly
        (36, 200, []),  # 1.44 times the share
        (74, 592, []),  # 2.96 times the number, at the same share
        (30, 160, [BROKEN]),  # 1.5 times the share
        (30, 160, []),
        (90, 600, [BROKEN]),  # 3 times the number that was reported last, at a smaller share
    ]

    for number, (failed, runs, reported) in enumerate(days):
        machine.add_failures(TUESDAY + timedelta(number), BROKEN, failed, runs)
        assert machine.send(WEDNESDAY + timedelta(number)) == reported, (failed, runs)
        assert (machine.issues()[BROKEN]["state"], machine.issues()[BROKEN]["reason"]) == (state, reason)


def test_the_weekly_list_has_the_open_and_the_newly_fixed_issues_and_stays_due_until_it_is_sent(machine: IssueMachine) -> None:
    open_issue, worked_on, accepted, fixed, fixed_long_ago = names = [f"fails/{name}" for name in ("open", "worked_on", "stays", "mended", "mended_long_ago")]
    first_day = MONDAY - timedelta(4)
    for name in names:
        machine.add_failures(first_day, name, 10, 100)
    machine.add_quiet_days(*(first_day + timedelta(number) for number in range(1, 13)))
    assert machine.send(first_day + timedelta(1)) == sorted(names)
    machine.set_state(first_day + timedelta(1), fixed_long_ago, "fixed")
    machine.set_state(first_day + timedelta(1), worked_on, "in_work", "row-of-the-task")
    machine.set_state(first_day + timedelta(1), accepted, "accepted", "It has to be so.")
    machine.set_state(THURSDAY, fixed, "fixed", "Mended by a pull request.")
    assert machine.send(SUNDAY) == []
    machine.add_failures(NEXT_MONDAY, "fails/brand_new", 10, 100)
    sent = len(machine.run.sent)

    assert machine.report(NEXT_MONDAY)[0] == 0
    assert len(machine.run.sent) == sent
    machine.run.send_exit_code = 1
    assert machine.report(NEXT_MONDAY, "--send")[0] == 1
    machine.run.send_exit_code = 0
    assert machine.send(NEXT_TUESDAY) == ["fails/brand_new"]

    assert len(machine.run.sent) == sent + 2
    text = machine.run.sent[-1][1]
    assert accepted not in text
    assert fixed_long_ago not in text
    issues = machine.issues()
    parts = {part.split()[0].strip(":,.*`"): part for part in re.split(r"(?=fails/)", text)[1:]}
    assert sorted(parts) == sorted([open_issue, worked_on, fixed, "fails/brand_new"])
    for name in (open_issue, worked_on, fixed):
        part = parts[name]
        for expected in (issues[name]["state"], issues[name]["reason"], issues[name]["what"]):
            assert expected in part
        without_dates = re.sub(r"\d{4}-\d\d-\d\d", "", part.replace(issues[name]["what"], ""))
        assert re.search(rf"\b{(NEXT_TUESDAY - first_day).days}\b", without_dates)

    assert machine.send(NEXT_TUESDAY + timedelta(1)) == []
    assert len(machine.run.sent) == sent + 2


def test_an_empty_weekly_list_is_not_sent_and_is_not_due_again_until_the_next_monday(machine: IssueMachine) -> None:
    machine.add_failures(SATURDAY, BROKEN, 10, 100)
    machine.add_quiet_days(*(SUNDAY + timedelta(number) for number in range(8)))
    assert machine.send(SUNDAY) == [BROKEN]
    machine.set_state(SUNDAY, BROKEN, "accepted", "It has to be so.")

    exit_code, printed = machine.report(NEXT_MONDAY, "--send")
    assert (exit_code, printed["output_state"], printed["days"], printed["reported"]) == (0, "checked", [str(SUNDAY)], [])
    machine.set_state(NEXT_MONDAY, BROKEN, "in_work", "row-of-the-task")
    exit_code, printed = machine.report(NEXT_MONDAY, "--send")
    assert (exit_code, printed["output_state"]) == (0, "nothing_due")
    assert machine.send(NEXT_MONDAY + timedelta(6)) == []
    assert len(machine.run.sent) == 1

    assert machine.send(NEXT_MONDAY + timedelta(7)) == []
    assert len(machine.run.sent) == 2
    assert BROKEN in machine.run.sent[-1][1]


def test_every_missed_day_is_checked_once_also_when_its_log_was_compressed_and_a_daily_file_is_left_over(machine: IssueMachine) -> None:
    also_broken = "fails/also_broken"
    machine.add_failures(FRIDAY, BROKEN, 10, 100)
    assert machine.send(SATURDAY) == [BROKEN]
    machine.add_failures(SATURDAY, also_broken, 20, 100)
    machine.add_failures(SUNDAY, also_broken, 10, 100)
    machine.add_quiet_days(NEXT_MONDAY)
    folder = machine.home / PROGRAM_RUNS
    daily_files = [folder / f"{day}.jsonl" for day in (FRIDAY, SATURDAY, SUNDAY)]
    with gzip.open(folder / f"week_{MONDAY}.jsonl.gz", "wb") as compressed:
        for file in daily_files:
            compressed.write(file.read_bytes())
    for file in daily_files[:-1]:  # the last one is left over, as after a compression that was interrupted
        file.unlink()

    exit_code, printed = machine.report(NEXT_TUESDAY, "--send")

    assert (exit_code, printed["reported"]) == (0, [also_broken])
    assert printed["days"] == [str(SATURDAY), str(SUNDAY), str(NEXT_MONDAY)]
    assert len(machine.run.sent) == 2
    issue = machine.issues()[also_broken]
    assert (issue["last_day"], issue["noted_total"], issue["latest_total"]) == (str(SUNDAY), 10, 10)
    assert issue["noted"] == pytest.approx(0.1)


@pytest.mark.parametrize("missing", ["log of program runs", "list of docs"])
def test_without_a_log_or_the_list_of_docs_it_exits_2_and_the_day_stays_unchecked(machine: IssueMachine, missing: str) -> None:
    machine.add_quiet_days(MONDAY)
    machine.add_mini_agent_cost(TUESDAY, "cold_reader", 12.0)
    assert machine.send(TUESDAY) == []
    if missing == "list of docs":
        machine.add_quiet_days(TUESDAY)
        machine.run.list_exit_code = 2
    saved = machine.issues_file.read_bytes()

    exit_code, printed = machine.report(WEDNESDAY, "--send")

    assert (exit_code, printed["output_state"]) == (2, "error")
    assert machine.run.sent == []
    assert machine.issues_file.read_bytes() == saved


def test_set_changes_one_issue_and_checks_no_day(machine: IssueMachine) -> None:
    other = "fails/also_broken"
    for name in (BROKEN, other):
        machine.add_failures(MONDAY, name, 10, 100)
    machine.add_failures(TUESDAY, "fails/broken_later", 10, 100)
    machine.send(TUESDAY)
    before = machine.issues()

    machine.set_state(WEDNESDAY, BROKEN, "in_work", "row-of-the-task")

    after = machine.issues()
    assert sorted(after) == sorted(before)
    assert after[other] == before[other]
    assert (after[BROKEN]["state"], after[BROKEN]["reason"]) == ("in_work", "row-of-the-task")
    assert after[BROKEN]["set_at"].startswith(str(WEDNESDAY))
    assert len(machine.run.sent) == 1

    saved = machine.issues_file.read_bytes()
    exit_code, printed = machine.report(THURSDAY, "--set", BROKEN, "in_work", "--reason", "row-of-the-task")
    assert (exit_code, printed["output_state"], printed["changed"]) == (0, "set", False)
    assert machine.issues_file.read_bytes() == saved
    exit_code, printed = machine.report(WEDNESDAY, "--set", "fails/nobody_knows_it", "fixed")
    assert (exit_code, printed["output_state"]) == (1, "unknown_issue")
    assert machine.issues_file.read_bytes() == saved
    assert machine.send(WEDNESDAY) == ["fails/broken_later"]


@pytest.mark.parametrize(
    "argv",
    [
        ["--set", BROKEN, "forgotten", "--reason", "Why."],
        ["--reason", "Why."],
        ["--send", "--set", BROKEN, "fixed"],
        ["--set", BROKEN, "in_work"],
        ["--set", BROKEN, "accepted"],
    ],
)
def test_bad_arguments_exit_2_and_change_nothing(machine: IssueMachine, argv: list[str]) -> None:
    machine.add_failures(MONDAY, BROKEN, 10, 100)
    machine.send(TUESDAY)
    saved = machine.issues_file.read_bytes()

    with pytest.raises(SystemExit) as stopped:
        machine.report(TUESDAY, *argv)

    assert stopped.value.code == 2
    assert machine.capsys.readouterr().out == ""
    assert machine.issues_file.read_bytes() == saved
    assert len(machine.run.sent) == 1


def test_a_run_counts_for_the_day_on_which_it_began_and_one_without_an_end_has_not_failed(machine: IssueMachine) -> None:
    machine.add_program_runs(TUESDAY, "over_midnight", 5, exit_code=2, cpu_seconds=800, begins="23:59:50", ends_at=f"{WEDNESDAY}T00:05:00Z")
    machine.add_program_runs(TUESDAY, "still_going", 96, has_end=False)
    machine.add_program_runs(TUESDAY, "still_going", 5, exit_code=2)
    machine.add_quiet_days(WEDNESDAY)

    assert machine.send(WEDNESDAY) == ["cpu/over_midnight", "fails/over_midnight"]
    assert machine.send(THURSDAY) == []


def test_runs_of_tests_and_what_has_no_name_are_left_out(machine: IssueMachine) -> None:
    test_runs: list[dict[str, Any]] = [
        {"checkout": "/home/someone/NN-test"},
        {"started_by": "nn-end-to-end-tests.service"},
        {"started_by": "nn-lifecycle-trial"},
    ]
    for number, options in enumerate(test_runs):
        machine.add_program_runs(TUESDAY, f"of_a_test_{number}", 10, exit_code=2, cpu_seconds=800, **options)
    machine.add_quiet_days(TUESDAY)
    at = f"{TUESDAY}T10:00:00.000Z"
    text = "x" * characters_that_cost(12.0)
    loaded = [loaded_doc(f"loaded_{number}__AA", text, at) for number in range(2)]
    machine.add_transcript("tools_manager", "s1", [*loaded, *read_doc("listed__AA", text, at=at), *read_doc("not_listed__AA", text, at=at)])
    machine.run = FakeRun(["listed__AA"])
    usage = {"input_tokens": 0, "cache_creation_input_tokens": characters_that_cost(12.0) // 4, "cache_read_input_tokens": 0, "output_tokens": 0}
    assert price_turn(MODEL, usage) >= 10
    machine.add_subagent("tools_manager", "s1", "agent-a1", "Explore", tool_call("typed", "Bash", {"command": "true"}, at=at, usage=usage))
    machine.add_subagent("tools_manager", "s1", "agent-a2", "none", tool_call("untyped", "Bash", {"command": "true"}, at=at, usage=usage))
    [description] = machine.home.rglob("agent-a2.meta.json")
    description.unlink()

    assert machine.send(WEDNESDAY) == ["price/doc/listed__AA", "price/subagent/Explore"]
