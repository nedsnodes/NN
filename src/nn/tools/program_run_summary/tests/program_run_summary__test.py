"""program_run_summary: no line of the log is ever lost, and what the weekly numbers count. The promises are in tools__contract, section 15."""

from __future__ import annotations

import gzip
import json
import subprocess
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.tools.program_run_summary.program_run_summary import ProgramRunSummaryPaths, run_program_run_summary, run_program_run_summary_cli

Json = dict[str, Any]

TODAY = date(2027, 3, 10)  # a Wednesday
MONDAY = date(2027, 3, 1)  # of the last finished week
AGENTS = ["maintenance_manager", "efficiency_manager"]


class SummaryTrial:
    """A home folder with a log, a source folder, and a fake of the program that sends messages."""

    def __init__(self, folder: Path) -> None:
        self.home, self.source = folder / "home", folder / "src"
        self.log = self.home / ".local/state/NN_logs/tools/program_runs"
        self.summaries = self.log.with_name("program_run_summaries")
        for path in (self.log, self.source / "nn"):
            path.mkdir(parents=True)
        self.today = TODAY
        self.sent: list[str] = []
        self.returncode, self.answer = 0, json.dumps({"output_state": "sent", "sent": AGENTS})
        self.number = 0

    def send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert command[-4:] == ["--from", "program-run-summary", "--to", ",".join(AGENTS)]
        self.sent.append(options["input"])
        return subprocess.CompletedProcess(command, self.returncode, stdout=self.answer, stderr="")

    def run(self, *, dry_run: bool = False) -> Json:
        self.write(self.today, '{"at": "now", "run": "this", "program": "nn.tools.program_run_summary", "arguments": []}')
        paths = ProgramRunSummaryPaths(home=self.home, source=self.source)
        result: Json = run_program_run_summary(paths=paths, run=self.send, today=self.today, dry_run=dry_run)
        return result

    def write(self, day: date, *lines: str) -> None:
        with (self.log / f"{day}.jsonl").open("a") as file:
            file.writelines(f"{line}\n" for line in lines)

    def add_run(self, day: date, program: str = "nn.tools.red_car", exit_code: int | None = 0, *, end: date | None = None, **fields: Any) -> None:
        """A run with its first line on this day, and its second on the day end, or none if exit_code is -1."""
        self.number += 1
        run = f"run{self.number}"
        first = {"at": f"{day}T10:00:00Z", "run": run, "program": program, "arguments": [], "started_by": "tester", "checkout": "/home/x/NN"}
        self.write(day, json.dumps(first | fields))
        if exit_code != -1:
            last = {"at": f"{end or day}T10:00:02Z", "run": run, "seconds": 2.0, "cpu_seconds": 0.5, "cpu_seconds_of_children": 0.25, "exit_code": exit_code}
            self.write(end or day, json.dumps(last))

    def add_program(self, name: str) -> None:
        folder = self.source / name.replace(".", "/")
        folder.mkdir(parents=True)
        (folder / "__main__.py").write_text("")

    @property
    def daily(self) -> dict[str, str]:
        return {file.name: file.read_text() for file in sorted(self.log.glob("*.jsonl"))}

    def compressed(self, monday: date = MONDAY) -> str:
        return gzip.decompress((self.log / f"week_{monday}.jsonl.gz").read_bytes()).decode()

    def summary(self, monday: date = MONDAY) -> Json:
        summary: Json = json.loads((self.summaries / f"week_{monday}.json").read_text())
        return summary


@pytest.fixture
def trial(tmp_path: Path) -> SummaryTrial:
    return SummaryTrial(tmp_path)


@pytest.fixture
def week(trial: SummaryTrial) -> SummaryTrial:
    """Runs on the first, a middle and the last day of the week that has just finished, and on two days of the present one."""
    for days in (0, 2, 6, 7, 8):
        trial.add_run(MONDAY + timedelta(days=days))
    return trial


def _all_lines(trial: SummaryTrial, days: dict[str, str]) -> str:
    """The lines of the finished week's daily files."""
    return "".join(text for name, text in days.items() if name < f"{MONDAY + timedelta(days=7)}")


def test_a_finished_week_is_summed_up_sent_and_compressed(week: SummaryTrial) -> None:
    before = week.daily
    result = week.run()
    assert (result["output_state"], result["changed"], result["dry_run"], result["warnings"]) == ("summed_up", True, False, [])
    assert [Path(path) for path in result["summaries"]] == [week.summaries / f"week_{MONDAY}.json"]
    assert week.compressed() == _all_lines(week, before)
    assert set(week.daily) == {f"{MONDAY + timedelta(days=days)}.jsonl" for days in (7, 8, 9)}
    assert week.summary()["programs"]["nn.tools.red_car"]["runs"] == 3
    assert len(week.sent) == 1
    assert "red_car" in week.sent[0]


def test_nothing_is_due_until_a_week_is_over(week: SummaryTrial) -> None:
    week.today = MONDAY + timedelta(days=6)
    assert week.run()["output_state"] == "nothing_due"
    assert not list(week.log.parent.rglob("week_*"))
    week.today = MONDAY + timedelta(days=7)
    assert week.run()["output_state"] == "summed_up"
    after = week.daily
    result = week.run()
    assert (result["output_state"], result["changed"], result["summaries"]) == ("nothing_due", False, [])
    assert set(week.daily) == set(after)
    assert len(week.sent) == 1


def test_several_finished_weeks_go_oldest_first(trial: SummaryTrial) -> None:
    mondays = [MONDAY - timedelta(days=days) for days in (21, 7, 0)]
    for monday in reversed(mondays):
        trial.add_run(monday)
    result = trial.run()
    assert [Path(path).name for path in result["summaries"]] == [f"week_{monday}.json" for monday in mondays]
    assert len(trial.sent) == 3
    assert [str(monday) in text for monday, text in zip(mondays, trial.sent, strict=True)] == [True] * 3
    assert all(trial.compressed(monday) for monday in mondays)


def test_a_dry_run_writes_and_sends_nothing(week: SummaryTrial) -> None:
    before = week.daily
    result = week.run(dry_run=True)
    assert result["dry_run"] is True
    assert result["planned_actions"]
    del before[f"{MONDAY + timedelta(days=8)}.jsonl"]
    assert before.items() <= week.daily.items()
    assert (week.sent, list(week.log.parent.rglob("week_*"))) == ([], [])


# No line is lost


def _folder_not_writable(trial: SummaryTrial) -> None:
    trial.summaries.mkdir()
    trial.summaries.chmod(0o500)


def _log_not_writable(trial: SummaryTrial) -> None:
    trial.run(dry_run=True)  # makes today's file
    trial.log.chmod(0o500)


def _no_folder(trial: SummaryTrial) -> None:
    trial.summaries.write_text("")


def _message_not_sent(trial: SummaryTrial) -> None:
    trial.returncode, trial.answer = 1, json.dumps({"output_state": "not_sent", "sent": []})


def _message_without_an_answer(trial: SummaryTrial) -> None:
    trial.returncode, trial.answer = 2, ""


def _repair(trial: SummaryTrial) -> None:
    trial.log.chmod(0o700)
    if trial.summaries.is_dir():
        trial.summaries.chmod(0o700)
    else:
        trial.summaries.unlink(missing_ok=True)
    trial.returncode, trial.answer = 0, json.dumps({"output_state": "sent", "sent": AGENTS})


FAILURES = {
    "folder_not_writable": _folder_not_writable,
    "no_folder": _no_folder,
    "message_not_sent": _message_not_sent,
    "message_without_an_answer": _message_without_an_answer,
    "log_not_writable": _log_not_writable,
}


@pytest.mark.parametrize("failure", FAILURES)
def test_a_step_that_fails_loses_nothing_and_the_next_run_finishes(week: SummaryTrial, failure: str) -> None:
    before = week.daily
    FAILURES[failure](week)
    result = week.run()
    assert result["output_state"] == "error"
    assert result["reasons"]
    week.log.chmod(0o700)
    assert _all_lines(week, week.daily) == _all_lines(week, before)
    _repair(week)
    assert week.run()["output_state"] == "summed_up"
    assert week.compressed() == _all_lines(week, before)
    assert _all_lines(week, week.daily) == ""
    assert week.summary()["programs"]["nn.tools.red_car"]["runs"] == 3


def test_a_run_that_stopped_before_it_deleted_the_daily_files_is_finished(week: SummaryTrial) -> None:
    before = week.daily
    week.run()
    compressed = week.compressed()
    for name, text in before.items():
        if name < f"{MONDAY + timedelta(days=7)}":
            (week.log / name).write_text(text)
    week.run()
    assert week.compressed() == compressed == _all_lines(week, before)
    assert _all_lines(week, week.daily) == ""
    assert len(week.sent) == 1


@pytest.mark.parametrize("difference", ["one_line_more", "a_day_more"])
def test_daily_files_with_lines_that_the_compressed_file_lacks_stay(week: SummaryTrial, difference: str) -> None:
    before = week.daily
    week.run()
    compressed = week.compressed()
    if difference == "one_line_more":
        name = f"{MONDAY}.jsonl"
        (week.log / name).write_text(before[name] + '{"at": "2027-03-01T23:59:59Z", "run": "late"}\n')
    else:
        week.add_run(MONDAY + timedelta(days=4))
    kept = _all_lines(week, week.daily)
    result = week.run()
    assert (result["output_state"], bool(result["reasons"])) == ("error", True)
    assert _all_lines(week, week.daily) == kept
    assert week.compressed() == compressed


def test_one_agent_without_the_message_is_a_warning(week: SummaryTrial) -> None:
    week.returncode, week.answer = 1, json.dumps({"output_state": "partly_sent", "sent": AGENTS[:1]})
    result = week.run()
    assert result["output_state"] == "summed_up"
    assert AGENTS[1] in str(result["warnings"])
    assert week.compressed()


@pytest.mark.parametrize("log", ["without_today", "missing"])
def test_a_log_that_has_stopped_is_an_error(week: SummaryTrial, capsys: pytest.CaptureFixture[str], log: str) -> None:
    (week.log / f"{TODAY}.jsonl").unlink(missing_ok=True)
    if log == "missing":
        week.log.rename(week.log.with_name("elsewhere"))
    before = week.daily
    paths = ProgramRunSummaryPaths(home=week.home, source=week.source)
    assert run_program_run_summary_cli([], paths, week.send, TODAY) == 2
    result = json.loads(capsys.readouterr().out)
    assert (result["output_state"], bool(result["reasons"])) == ("error", True)
    assert week.daily == before
    assert (week.sent, list(week.log.parent.rglob("week_*"))) == ([], [])


# What is counted


def test_runs_are_counted_for_each_program(trial: SummaryTrial) -> None:
    for exit_code in (0, None, 1, 1, 2, 130, -1):
        trial.add_run(MONDAY, exit_code=exit_code)
    trial.add_run(MONDAY + timedelta(days=3), "nn.tools.blue_van", started_by="nn-red-car.service")
    trial.add_run(MONDAY + timedelta(days=4), "nn.tools.blue_van", checkout="/home/x/NN-test")
    trial.add_run(MONDAY + timedelta(days=4), "nn.tools.only_tested", checkout="/home/x/NN-test")
    trial.run()
    programs = trial.summary()["programs"]
    assert set(programs) == {"nn.tools.red_car", "nn.tools.blue_van"}
    red_car = programs["nn.tools.red_car"]
    assert {key: red_car[key] for key in ("runs", "exit_1", "exit_2_or_more", "no_end")} == {"runs": 7, "exit_1": 2, "exit_2_or_more": 2, "no_end": 1}
    assert (red_car["seconds"], red_car["cpu_seconds"]) == (pytest.approx(12), pytest.approx(4.5))
    assert red_car["started_by"] == {"tester": 7}
    blue_van = programs["nn.tools.blue_van"]
    assert (blue_van["runs"], blue_van["started_by"]) == (1, {"nn-red-car.service": 1})
    assert blue_van["last_use"].startswith(f"{MONDAY + timedelta(days=3)}")


def test_a_run_over_the_edge_of_a_week_counts_where_it_began(trial: SummaryTrial) -> None:
    trial.add_run(MONDAY - timedelta(days=1), exit_code=1, end=MONDAY)
    trial.add_run(MONDAY, "nn.tools.blue_van")
    trial.run()
    before = trial.summary(MONDAY - timedelta(days=7))["programs"]["nn.tools.red_car"]
    assert (before["runs"], before["no_end"], before["exit_1"], before["seconds"]) == (1, 1, 0, 0)
    after = trial.summary()
    assert set(after["programs"]) == {"nn.tools.blue_van"}
    assert after["unreadable_lines"] == 0


def test_damaged_lines_are_counted_and_kept(week: SummaryTrial) -> None:
    damaged = ['{"at": "2027-03-01T10', "[]", '"text"', "{}", "\ufffd not JSON"]
    week.write(MONDAY, *damaged)
    with (week.log / f"{MONDAY}.jsonl").open("ab") as file:
        file.write(b"\xff\xfe\n")
    before = b"".join((week.log / f"{MONDAY + timedelta(days=days)}.jsonl").read_bytes() for days in (0, 2, 6))
    week.run()
    assert week.summary()["unreadable_lines"] == len(damaged) + 1
    assert week.summary()["programs"]["nn.tools.red_car"]["runs"] == 3
    assert gzip.decompress((week.log / f"week_{MONDAY}.jsonl.gz").read_bytes()) == before


def test_the_last_use_is_known_from_all_weeks(trial: SummaryTrial) -> None:
    first = MONDAY - timedelta(days=14)
    trial.add_run(first, "nn.tools.blue_van")
    trial.today = first + timedelta(days=7)
    trial.run()
    trial.today = TODAY
    trial.add_run(MONDAY)
    trial.run()
    summary = trial.summary()
    assert set(summary["programs"]) == {"nn.tools.red_car"}
    assert summary["last_use"]["nn.tools.blue_van"].startswith(str(first))
    assert summary["last_use"]["nn.tools.red_car"].startswith(str(MONDAY))
    assert summary["log_began"].startswith(str(first))


# Programs that nobody uses


def _unused(trial: SummaryTrial, age: int) -> str:
    """unused of the summary of a week, when the log is so many days old on the day of the run."""
    began = TODAY - timedelta(days=age)
    for name in ("nn.tools.old_tool", "nn.tools.never_run", "nn.tools.in_use"):
        trial.add_program(name)
    (trial.source / "nn/tools/project/.venv/lib/outside").mkdir(parents=True)
    (trial.source / "nn/tools/project/.venv/lib/outside/__main__.py").write_text("")
    for name in ("nn.tools.old_tool", "nn.tools.deleted_tool"):
        trial.add_run(began, name)
    trial.add_run(MONDAY, "nn.tools.in_use")
    trial.run()
    return json.dumps(trial.summary()["unused"])


def test_nothing_is_unused_while_the_log_is_young(trial: SummaryTrial) -> None:
    assert json.loads(_unused(trial, 59)) in ([], {})


def test_programs_without_a_run_for_60_days_are_unused(trial: SummaryTrial) -> None:
    unused = _unused(trial, 70)
    assert "nn.tools.old_tool" in unused
    assert str(TODAY - timedelta(days=70)) in unused
    assert "nn.tools.never_run" in unused
    assert "null" in unused
    for name in ("in_use", "deleted_tool", "outside"):
        assert name not in unused


def _unused_scripts(trial: SummaryTrial, *files: str) -> Json:
    """unused of the last summary, when each of these scripts ran 70 days ago, busy_hook.py also last week, and src/nn has these files."""
    for path in files:
        (trial.source / "nn" / path).parent.mkdir(parents=True, exist_ok=True)
        (trial.source / "nn" / path).write_text("")
    for name in ("old_hook.py", "busy_hook.py", "del.py", "hook.py"):
        trial.add_run(TODAY - timedelta(days=70), name)
    trial.add_run(MONDAY, "busy_hook.py")
    trial.run()
    unused: Json = trial.summary()["unused"]
    return unused


def test_a_script_is_unused_only_while_the_repo_has_it(trial: SummaryTrial) -> None:
    unused = _unused_scripts(trial, "agent_systems/hooks/old_hook.py", "tools/busy_hook.py")
    assert set(unused) == {"old_hook.py"}
    assert str(TODAY - timedelta(days=70)) in str(unused["old_hook.py"])


def test_a_script_of_a_library_is_not_the_repos(trial: SummaryTrial) -> None:
    assert _unused_scripts(trial, "tools/project/.venv/lib/library/del.py") in ({}, [])
