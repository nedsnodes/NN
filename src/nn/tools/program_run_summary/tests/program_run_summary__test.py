"""program_run_summary: no line of the log is ever lost, and what the weekly numbers count. The promises are in tools__contract, section 15."""

from __future__ import annotations

import gzip
import json
import random
import re
import resource
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import nn
from nn.tools.program_run_summary.program_run_summary import ProgramRunSummaryPaths, run_program_run_summary, run_program_run_summary_cli

Json = dict[str, Any]

TODAY = date(2027, 3, 10)  # a Wednesday
MONDAY = date(2027, 3, 1)  # of the last finished week
AGENTS = ["maintenance_manager", "efficiency_manager"]
PROGRAM = 'from nn.common import something\n\nif __name__ == "__main__":\n    something.main()\n'


class SummaryTrial:
    """A home folder with a log and the copies of the Mac's log, a source folder, and a fake of the program that sends messages."""

    def __init__(self, folder: Path) -> None:
        self.home, self.source = folder / "home", folder / "src"
        self.log = self.home / ".local/state/NN_logs/tools/program_runs"
        self.summaries = self.log.with_name("program_run_summaries")
        self.mac_log = self.home / ".local/state/nn-agents/mac-state/program_runs"
        for path in (self.log, self.source / "nn"):
            path.mkdir(parents=True)
        self.today = TODAY
        self.sent: list[str] = []
        self.returncode, self.answer = 0, json.dumps({"output_state": "sent", "sent": AGENTS})
        self.number = 0
        self.largest_file: int | None = None  # what fits on the disk, for one file

    def send(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        assert command[-4:] == ["--from", "program-run-summary", "--to", ",".join(AGENTS)]
        self.sent.append(options["input"])
        return subprocess.CompletedProcess(command, self.returncode, stdout=self.answer, stderr="")

    def run(self, *, dry_run: bool = False) -> Json:
        self.write(self.today, '{"at": "now", "run": "this", "program": "nn.tools.program_run_summary", "arguments": []}')
        paths = ProgramRunSummaryPaths(home=self.home, source=self.source)
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        if self.largest_file:
            resource.setrlimit(resource.RLIMIT_FSIZE, (self.largest_file, limits[1]))
        try:
            result: Json = run_program_run_summary(paths=paths, run=self.send, today=self.today, dry_run=dry_run)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        return result

    def write(self, day: date, *lines: str, mac: bool = False) -> None:
        folder = self.mac_log if mac else self.log
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"{day}.jsonl").open("a") as file:
            file.writelines(f"{line}\n" for line in lines)

    def add_run(
        self,
        day: date,
        program: str = "nn.tools.red_car",
        exit_code: int | None = 0,
        *,
        end: date | None = None,
        times: tuple[float, float] = (2.0, 0.5),
        mac: bool = False,
        **fields: Any,
    ) -> None:
        """A run with its first line on this day, and its second on the day end, or none if exit_code is -1. times are its seconds and cpu_seconds."""
        self.number += 1
        run = f"run{self.number}"
        first = {"at": f"{day}T10:00:00Z", "run": run, "program": program, "started_by": "tester", "checkout": "/home/x/NN"}
        if not mac:  # the copies of the Mac's lines come without the arguments
            first["arguments"] = []
        self.write(day, json.dumps(first | fields), mac=mac)
        if exit_code != -1:
            last = {
                "at": f"{end or day}T10:00:02Z",
                "run": run,
                "seconds": times[0],
                "cpu_seconds": times[1],
                "cpu_seconds_of_children": 0.25,
                "exit_code": exit_code,
            }
            self.write(end or day, json.dumps(last), mac=mac)

    def add_program(self, name: str) -> None:
        self.add_module(f"{name.replace('.', '/')}/__main__.py", "")

    def add_module(self, path: str, text: str = PROGRAM) -> None:
        file = self.source / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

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
    assert (result["output_state"], result["changed"], result["dry_run"], result["reasons"]) == ("summed_up", True, False, [])
    assert [Path(path) for path in result["summaries"]] == [week.summaries / f"week_{MONDAY}.json"]
    assert week.compressed() == _all_lines(week, before)
    assert set(week.daily) == {f"{MONDAY + timedelta(days=days)}.jsonl" for days in (7, 8, 9)}
    assert week.summary()["programs"]["nn.tools.red_car"]["runs"] == 3
    assert week.summary()["mac_programs"] == {}  # nothing was copied from the Mac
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


def _disk_full(trial: SummaryTrial) -> None:
    """The disk is full when the compressed file is half written: this week has more than fits."""
    junk = random.Random(1)
    trial.write(MONDAY + timedelta(days=1), *(json.dumps({"junk": junk.randbytes(40).hex()}) for _ in range(1500)))
    trial.largest_file = 20_000


def _message_not_sent(trial: SummaryTrial) -> None:
    trial.returncode, trial.answer = 1, json.dumps({"output_state": "not_sent", "sent": []})


def _message_without_an_answer(trial: SummaryTrial) -> None:
    trial.returncode, trial.answer = 2, ""


def _repair(trial: SummaryTrial) -> None:
    trial.largest_file = None
    trial.returncode, trial.answer = 0, json.dumps({"output_state": "sent", "sent": AGENTS})


FAILURES = {
    "disk_full": _disk_full,
    "message_not_sent": _message_not_sent,
    "message_without_an_answer": _message_without_an_answer,
}


@pytest.mark.parametrize("failure", FAILURES)
def test_a_step_that_fails_loses_nothing_and_the_next_run_finishes(week: SummaryTrial, failure: str) -> None:
    FAILURES[failure](week)
    before = week.daily
    result = week.run()
    assert result["output_state"] == "error"
    assert result["reasons"]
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


def test_one_agent_without_the_message_is_named_and_all_else_is_done(week: SummaryTrial, capsys: pytest.CaptureFixture[str]) -> None:
    week.returncode, week.answer = 1, json.dumps({"output_state": "partly_sent", "sent": AGENTS[:1]})
    week.write(TODAY, "{}")
    paths = ProgramRunSummaryPaths(home=week.home, source=week.source)
    assert run_program_run_summary_cli([], paths, week.send, TODAY) == 1
    result = json.loads(capsys.readouterr().out)
    assert (result["output_state"], result["changed"]) == ("partly_sent", True)
    assert AGENTS[1] in " ".join(result["reasons"])
    assert week.compressed()
    assert _all_lines(week, week.daily) == ""
    assert week.run()["output_state"] == "nothing_due"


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
    for starter in ("nn-standard-exercises.service", "nn-end-to-end-tests.service", "nn-lifecycle-trial"):
        trial.add_run(MONDAY + timedelta(days=4), "nn.tools.blue_van", started_by=starter)
        trial.add_run(MONDAY + timedelta(days=4), "nn.tools.only_tested", started_by=starter)
    trial.run()
    programs = trial.summary()["programs"]
    assert set(trial.summary()["last_use"]) == set(programs)
    assert set(programs) == {"nn.tools.red_car", "nn.tools.blue_van"}
    red_car = programs["nn.tools.red_car"]
    assert {key: red_car[key] for key in ("runs", "exit_1", "exit_2_or_more", "no_end")} == {"runs": 7, "exit_1": 2, "exit_2_or_more": 2, "no_end": 1}
    assert (red_car["seconds"], red_car["cpu_seconds"]) == (pytest.approx(12), pytest.approx(4.5))
    assert red_car["started_by"] == {"tester": 7}
    blue_van = programs["nn.tools.blue_van"]
    assert (blue_van["runs"], blue_van["started_by"]) == (1, {"nn-red-car.service": 1})
    assert blue_van["last_use"].startswith(f"{MONDAY + timedelta(days=3)}")


def test_the_macs_runs_are_counted_apart_and_its_files_stay(trial: SummaryTrial) -> None:
    sunday = MONDAY + timedelta(days=6)
    trial.add_run(MONDAY, exit_code=1)
    trial.add_run(MONDAY, exit_code=2, mac=True)
    trial.add_run(sunday, exit_code=-1, mac=True)
    trial.add_run(MONDAY + timedelta(days=2), "nn.tools.mac_only", mac=True)
    trial.write(sunday, "damaged", mac=True)
    for day in (MONDAY - timedelta(days=1), sunday + timedelta(days=1)):  # not of this week
        trial.add_run(day, mac=True)
        trial.write(day, "damaged", mac=True)
    before = {file.name: file.read_bytes() for file in trial.mac_log.iterdir()}
    assert trial.run()["output_state"] == "summed_up"
    summary = trial.summary()
    keys = ("runs", "no_end", "exit_1", "exit_2_or_more")
    counts = {computer: {name: tuple(program[key] for key in keys) for name, program in summary[computer].items()} for computer in ("programs", "mac_programs")}
    assert counts == {
        "programs": {"nn.tools.red_car": (1, 0, 1, 0)},
        "mac_programs": {"nn.tools.red_car": (2, 1, 0, 1), "nn.tools.mac_only": (1, 0, 0, 0)},
    }
    assert summary["unreadable_lines"] == 1
    assert {file.name: file.read_bytes() for file in trial.mac_log.iterdir()} == before


@pytest.mark.parametrize(("weeks", "mac"), [(1, False), (2, False), (1, True)])
def test_a_run_over_the_edge_of_a_week_counts_in_both(trial: SummaryTrial, weeks: int, *, mac: bool) -> None:
    """It begins on a Sunday, and ends in the next week or in the one after."""
    programs = "mac_programs" if mac else "programs"
    began = MONDAY - timedelta(days=7 * weeks - 6)
    first_week, end = began - timedelta(days=6), MONDAY + timedelta(days=1)
    trial.add_run(began, exit_code=1, end=end, mac=mac)
    trial.add_run(MONDAY - timedelta(days=7), "nn.tools.blue_van")
    if mac:  # a week is summed up only if ned-box's own log has it
        trial.add_run(MONDAY, "nn.tools.blue_van")
    trial.today = first_week + timedelta(days=7)
    trial.run()
    before = trial.summary(first_week)
    red_car = before[programs]["nn.tools.red_car"]
    assert (red_car["runs"], red_car["no_end"], red_car["exit_1"], red_car["seconds"]) == (1, 1, 0, 0)
    [(run, still_open)] = before["open_runs"].items()
    assert (run, still_open["program"], still_open["at"]) == ("run1", "nn.tools.red_car", f"{began}T10:00:00Z")
    trial.today = TODAY
    trial.run()
    after = trial.summary()
    assert set(after[programs]) == {"nn.tools.red_car"}
    red_car = after[programs]["nn.tools.red_car"]
    assert (red_car["runs"], red_car["no_end"], red_car["exit_1"], red_car["seconds"]) == (0, 0, 1, 2)
    assert after["last_use"]["nn.tools.red_car"].startswith(str(end))
    assert after["open_runs"] == {}


def test_a_run_that_never_ended_is_open_for_60_days(trial: SummaryTrial) -> None:
    sunday = MONDAY + timedelta(days=6)
    for days, program in ((62, "nn.tools.long_gone"), (50, "nn.tools.still_open")):
        trial.add_run(sunday - timedelta(days=days), program, exit_code=-1)
    trial.add_run(MONDAY)
    trial.run()
    assert [run["program"] for run in trial.summary()["open_runs"].values()] == ["nn.tools.still_open"]


def test_an_end_without_a_beginning_is_ignored(week: SummaryTrial) -> None:
    week.write(
        MONDAY, json.dumps({"at": f"{MONDAY}T09:00:00Z", "run": "unknown", "seconds": 9.0, "cpu_seconds": 9.0, "cpu_seconds_of_children": 0, "exit_code": 1})
    )
    week.run()
    summary = week.summary()
    assert (summary["unreadable_lines"], summary["programs"]["nn.tools.red_car"]["seconds"]) == (0, 6)


def test_the_summary_reads_what_a_real_program_logs(trial: SummaryTrial) -> None:
    script = trial.home / "trial_script.py"
    script.write_text("import sys\n\nimport nn\n\nsys.exit(1)\n")
    source = str(Path(str(nn.__file__)).parents[1])
    environment = {"PATH": "/usr/bin:/bin", "HOME": str(trial.home), "PYTHONPATH": source, "NN_AGENT_NAME": "red_car_manager"}
    assert "PYTEST_VERSION" not in environment
    assert subprocess.run([sys.executable, str(script)], env=environment, check=False).returncode == 1
    [file] = trial.log.iterdir()
    day = date.fromisoformat(file.stem)
    trial.today = datetime.now(UTC).date() + timedelta(days=7)
    trial.run()
    summary = trial.summary(day - timedelta(days=day.weekday()))
    program = summary["programs"]["trial_script.py"]
    assert (program["runs"], program["exit_1"], program["no_end"], program["started_by"]) == (1, 1, 0, {"red_car_manager": 1})
    assert (summary["unreadable_lines"], summary["open_runs"]) == (0, {})


# The message


def test_the_message_has_the_ten_first_of_each_list_and_says_what_to_do(trial: SummaryTrial) -> None:
    for number in range(12):  # tool_11 uses the most CPU, and tool_00 takes the longest
        trial.add_run(MONDAY, f"nn.tools.tool_{number:02}", times=(100.0 - number, 1.0 + number))
    for number, failures in ((3, 1), (4, 3), (5, 2)):
        for _ in range(failures):
            trial.add_run(MONDAY, f"nn.tools.tool_{number:02}", exit_code=2, times=(0, 0))
    trial.add_run(MONDAY, "nn.tools.tool_06", exit_code=1, times=(0, 0))
    for name, exit_code, cpu_seconds in (("mac_slow", 0, 9.0), ("mac_broken", 2, 1.0), ("mac_broken", 2, 1.0), ("mac_flaky", 2, 0.5)):
        trial.add_run(MONDAY, f"nn.tools.{name}", exit_code, times=(1.0, cpu_seconds), mac=True)
    for name in ("nn.tools.old_tool", "nn.tools.never_run"):
        trial.add_program(name)
    trial.add_run(TODAY - timedelta(days=70), "nn.tools.old_tool")
    trial.run()
    text = trial.sent[-1]
    lists = [(part.splitlines()[0], names) for part in text.split("\n\n") if (names := re.findall(r"^- (nn\.tools\.\w+)", part, re.MULTILINE))]
    by_cpu, by_time, failing, mac_by_cpu, mac_failing, unused = [names for _, names in lists]
    assert ["Mac" in heading for heading, _ in lists] == [False, False, False, True, True, False]
    assert mac_by_cpu == ["nn.tools.mac_slow", "nn.tools.mac_broken", "nn.tools.mac_flaky"]
    assert mac_failing == ["nn.tools.mac_broken", "nn.tools.mac_flaky"]
    assert re.search(r"\bMac\D*4 runs\D*3 programs", text)  # ned-box has 19 runs of 12 programs
    assert by_cpu == [f"nn.tools.tool_{number:02}" for number in range(11, 1, -1)]
    assert by_time == [f"nn.tools.tool_{number:02}" for number in range(10)]
    assert failing == ["nn.tools.tool_04", "nn.tools.tool_05", "nn.tools.tool_03"]
    assert set(unused) == {"nn.tools.old_tool", "nn.tools.never_run"}
    [old_tool] = [line for line in text.splitlines() if "old_tool" in line]
    assert str(TODAY - timedelta(days=70)) in old_tool
    assert all(re.search(rf"^{agent}: ", text, re.MULTILINE) for agent in AGENTS)
    assert str(trial.summaries / f"week_{MONDAY}.json") in text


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
    later = MONDAY + timedelta(days=2)
    trial.add_run(MONDAY, "nn.tools.on_both", mac=True)
    trial.add_run(later, "nn.tools.on_both")
    trial.add_program("nn.tools.used_on_mac")
    trial.add_run(later, "nn.tools.used_on_mac", mac=True)
    trial.add_run(TODAY - timedelta(days=65), "nn.tools.used_on_mac")
    unused = _unused(trial, 70)
    assert "nn.tools.old_tool" in unused
    assert str(TODAY - timedelta(days=70)) in unused
    assert "nn.tools.never_run" in unused
    assert "null" in unused
    for name in ("in_use", "deleted_tool", "outside", "used_on_mac"):
        assert name not in unused
    last_use = trial.summary()["last_use"]
    assert [last_use[f"nn.tools.{name}"][:10] for name in ("used_on_mac", "on_both")] == [str(later)] * 2  # the later one of the two computers


def test_programs_are_found_in_the_code_by_their_module(trial: SummaryTrial) -> None:
    hooks = "nn/agent_systems/hooks"
    refuses = 'import nn\n\nif __name__ == "__main__":\n    raise SystemExit("Run python -m nn.tools.old_tool instead.")\n'
    for path in (f"{hooks}/old_hook.py", f"{hooks}/busy_hook.py", f"{hooks}/busy_module.py", f"{hooks}/never_hook.py"):
        trial.add_module(path)
    trial.add_module(f"{hooks}/mac_job.py")  # the Mac's log has its runs, so it is no exception
    trial.add_module("nn/tools/mac/job.plist", "<array><string>-m</string><string>nn.agent_systems.hooks.mac_job</string></array>\n")
    # No programs, or not of this log:
    trial.add_module(f"{hooks}/part_of_one.py", "import nn\n")
    trial.add_module(f"{hooks}/without_nn.py", 'import sys\n\nif __name__ == "__main__":\n    sys.exit(0)\n')
    trial.add_module(f"{hooks}/refuses.py", refuses)
    trial.add_module(f"{hooks}/helper__common.py")
    trial.add_module(f"{hooks}/tests/hook__test.py")
    trial.add_module("nn/tools/gdocs_tools/nn_gdocs/part.py")
    trial.add_module("nn/tools/project/.venv/lib/library.py")
    trial.add_module(f"{hooks}/gate_job.py")
    trial.add_module("nn/design_to_main/merge/merge_gate_launch.py", 'COMMANDS = ["nn.agent_systems.hooks.gate_job"]\n')
    for name in ("standard_exercises_run", "named_agent_lifecycle_end_to_end_test"):
        trial.add_program(f"nn.test_systems.{name}")
    long_ago = TODAY - timedelta(days=70)
    for name in ("old_hook.py", "busy_hook.py", "del.py", "refuses.py"):  # run by path
        trial.add_run(long_ago, name)
    trial.add_run(MONDAY, "busy_hook.py")
    trial.add_run(MONDAY, "nn.agent_systems.hooks.busy_module")
    trial.run()
    unused = trial.summary()["unused"]
    assert set(unused) == {f"nn.agent_systems.hooks.{name}" for name in ("old_hook", "never_hook", "mac_job")}
    assert str(long_ago) in str(unused["nn.agent_systems.hooks.old_hook"])
    assert unused["nn.agent_systems.hooks.never_hook"] is None
