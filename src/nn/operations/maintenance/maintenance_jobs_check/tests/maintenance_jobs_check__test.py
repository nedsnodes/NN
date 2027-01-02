"""maintenance_jobs_check: each kind of silently stopped job is found and told once, and a healthy ned-box gives no message."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from nn.operations.maintenance.maintenance_jobs_check.maintenance_jobs_check import CheckPaths, run_maintenance_jobs_check_cli
from nn.operations.maintenance.repeated_code_find.repeated_code_find import run_repeated_code_find_cli
from nn.operations.maintenance.tests.command_output__common import read_command_output

SENDER_MODULE = "nn.agent_systems.named_agents.send_named_agent_message"
DAY = timedelta(days=1)
A_BIT = 0.1  # hours: six minutes inside or outside a limit
WEEK_OF_HOURS = 7 * 24


# What ssh and rsync print between the JSON lines of the Mac's logs, one line of it not valid UTF-8 (surrogateescape).
NOISE = ("2026-12-28 08:00:00 rsync exit 255", "\udcff\udcfe")
ROUND_FOR_TESTS = "repeated_code_find list --tests"  # the command that only the problem for test_systems_manager gives
CUT_OFF = '{"output_state": "pu'  # half a line, which does harm only after the line that counts


# Three functions with nothing in common. Every two copies of one are a repeat, and what all its copies share is one more: a block.
FUNCTIONS = {
    "orders": """
    total = 0
    count = 0
    for order in given:
        if order.paid:
            total += order.amount
            count += 1
        else:
            report_unpaid(order, level=2)
    average = total / max(count, 1)
    if average > 100:
        average = round(average, 2)
    save_report(total, average)
    return total
""",
    "settings": """
    settings = {}
    with given.open() as file:
        for line in file:
            name, _, value = line.partition("=")
            if not value:
                raise ValueError(line)
            while name.startswith(" "):
                name = name[1:]
            settings[name] = value
    settings.setdefault("color", "red")
    del settings["old"]
    return settings
""",
    "pages": """
    try:
        page = fetch_page(given.url, timeout=5)
    except ConnectionError as error:
        log_failure(error)
        return None
    titles = sorted(page.titles, key=len)
    assert titles
    given.cache[page.url] = titles[-1]
    page.close()
    print(page.url, titles[0])
    yield from titles
""",
}


def run_git(repo: Path, *arguments: str, **environment: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=a", "-c", "user.email=a@example.com", *arguments]
    return subprocess.run(command, check=True, capture_output=True, text=True, env=os.environ | environment).stdout


class NedBox:
    """A home folder in which every job has run just within its limit, and fakes for systemctl and the message sender. git is real."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str], NN_template: Path) -> None:
        self.home, self.capsys = folder / "home", capsys
        self.now = datetime(2026, 12, 28, 16, 30, tzinfo=UTC)
        self.state = self.home / ".local/state/nn-agents"
        self.own = self.state / "maintenance_manager"
        self.mac = self.state / "mac-state"
        self.all_tests = self.home / ".local/state/NN_logs/test_systems/all_tests.jsonl"
        self.units = self.home / ".config/systemd/user"
        self.repo = self.home / "NN"
        self.btrbk, self.timeshift = folder / "btrbk.log", folder / "timeshift"
        self.apt_stamps, self.restart_mark = folder / "apt_periodic", folder / "reboot-required"
        self.restart_mark_made = self.now
        self.updates_result = "success"  # of the last run of apt-daily-upgrade.service
        self.livepatch_exit_code = 1  # 0: the kernel needs a restart
        self.told = self.own / "maintenance-jobs-check-reported.json"
        self.timers: dict[str, float | None] = {}  # each listed timer, and the hours until its next run
        self.next_run_is_0: set[str] = set()  # the other way in which systemctl says that a timer has no next run
        self.running: set[str] = set()  # the timers whose job is running now
        self.failures: dict[str, Exception | tuple[int, str]] = {}  # a program, systemctl's show or git's prune, and how it fails
        self.judges: dict[str, str] = {}  # of the projects other than NN
        self.messages: dict[str, str] = {}  # what each agent was sent, or would have been if sending had worked
        shutil.copytree(NN_template, self.repo)
        self.refresh()
        link = self.units / "timers.target.wants/nn-sweep.timer"  # as systemctl enable makes it
        link.parent.mkdir()
        link.symlink_to(self.units / "nn-sweep.timer")

    @staticmethod
    def write(path: Path, *lines: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{line}\n" for line in lines), errors="surrogateescape")

    def ago(self, hours: float) -> datetime:
        return self.now - timedelta(hours=hours)

    def ago_in_local_time(self, hours: float) -> str:
        """A time without a zone, as programs on ned-box write it."""
        return self.ago(hours).astimezone().strftime("%Y-%m-%d %H:%M:%S")

    # Each of these writes one record, as the program that keeps it does.
    def sweep(self, hours: float) -> None:
        self.write(self.own / "transcript-sweep.jsonl", json.dumps({"time": self.ago(hours).isoformat(), "output_state": "error"}))

    def digest(self, hours: float | None, signs: float | None = 27 - A_BIT) -> None:
        """The digest's next count of the failed calls has been due for this long, or there was none. It searched for signs that long ago, or never."""
        lines: list[tuple[float, dict[str, Any]]] = []
        if hours is not None:
            lines.append((WEEK_OF_HOURS + hours, {"window": {"minutes": 1440}, "sign_hits": None}))  # without mistakes, as in the log's older lines
        if signs is not None:
            lines.append((signs, {"window": None, "mistakes": None, "sign_hits": {}}))
        lines.sort(key=lambda line: -line[0])  # the oldest first
        self.write(self.own / "failed-calls-digest.jsonl", *[json.dumps({"time": self.ago(age).isoformat(), **fields}) for age, fields in lines])

    def late_signs(self, signs: float | None) -> None:
        """The digest counted the failed calls an hour ago, but its last search for signs worked that long ago, or never."""
        self.digest(1 - WEEK_OF_HOURS, signs=signs)

    def moments(self, hours: float) -> None:
        """The newest file with a moment, an older one, and an empty one, in which nothing was saved yet."""
        for session, age, lines in (("session_new", hours, ["{}"]), ("session_old", hours + 100, ["{}"]), ("session_empty", 0.5, [])):
            path = self.state / "agent_temp_files_kept" / session / "moments.jsonl"
            self.write(path, *lines)
            os.utime(path, (self.ago(age).timestamp(),) * 2)

    def btrbk_success(self, hours: float) -> None:
        times = [self.ago(age).astimezone().strftime("%Y-%m-%dT%H:%M:%S%z") for age in (hours, 0.5)]
        self.write(self.btrbk, f"{times[0]} finished success - - - -", f"{times[1]} snapshot success /a / - -", f"{times[1]} finished aborted - - - -")

    def snapshot(self, hours: float) -> None:
        """A finished snapshot, and a newer one that isn't finished."""
        for age, last_line in ((hours, "RSYNC Snapshot saved successfully (14s)"), (1, "rsync is still running")):
            start = self.ago(age).astimezone().strftime("%Y-%m-%d_%H-%M-%S")
            control = f"Created control file: /run/timeshift/1/backup/timeshift/snapshots/{start}/info.json"
            self.write(self.timeshift / f"{start}_backup.log", f"[10:00:02] {control}", f"[10:00:14] {last_line}")

    def mac_status(
        self,
        hours: float,
        exit_code: int = 0,
        drift_check_exit_code: int = 1,
        launchctl_works: bool = True,
        **pages: float | None,
    ) -> None:
        """pages: how long ago each folder of pages was fetched, or None for never."""
        fetched = {"NN-pages": pages.get("pages", 24 - A_BIT), "NN-closed-pages": pages.get("closed_pages", 24 - A_BIT)}
        jobs = [
            f"-\t{exit_code}\tcom.nedsnodes.nn-mac-programs-update",
            f"-\t{drift_check_exit_code}\tcom.nedsnodes.nn-instructions-drift-check",
            "-\t2\tcom.example.other",
            "41707\t0\tcom.nedsnodes.nn-push",
        ]
        if not launchctl_works:
            jobs = ["unknown (launchctl failed)"]
        self.write(
            self.mac / "mac-status.txt",
            f"time: {self.ago_in_local_time(hours)} {self.ago(hours).astimezone():%Z}",
            "nn_head: abc",
            *[f"fetched {name}: {self.ago_in_local_time(age)} {self.ago(age).astimezone():%Z}" for name, age in fetched.items() if age is not None],
            "launchd:",
            *jobs,
            "settings_sha256: abc",
        )

    def add_mac_job(self, name: str) -> None:
        """Add the file of a job of the Mac to HOME/NN, which doesn't load the job on the Mac."""
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
            "<!-- Install it on the Mac. -->",
            f'<plist version="1.0"><dict><key>Label</key><string>com.nedsnodes.{name}</string>',
            "<key>ProgramArguments</key><array><string>__HOME__/NN/run</string></array></dict></plist>",
        ]
        self.write(self.repo / f"src/nn/operations/mac/{name}.plist", *lines)

    def push(self, hours: float, *reasons: str) -> None:
        """The Mac's last push that worked, and a newer one that failed: at updating NN if there are reasons, otherwise at copying."""
        no_update = {"output_state": "error", "nn_update": "failed"}
        lines = [
            no_update | {"reasons": ["an old reason"], "time": self.ago(hours + 1).isoformat()},
            {"output_state": "pushed", "nn_update": "up_to_date", "time": self.ago(hours).isoformat()},
            {"output_state": "error", "nn_update": "up_to_date", "reasons": ["rsync"]} | (no_update | {"reasons": list(reasons)} if reasons else {}),
        ]
        lines[-1]["time"] = self.ago(0.5).isoformat()
        self.write(self.mac / "logs/mac-transcripts-push.log", CUT_OFF, *map(json.dumps, lines), *NOISE)

    def cut_off_push(self) -> None:
        with (self.mac / "logs/mac-transcripts-push.log").open("a") as log:
            log.write(f"{CUT_OFF}\n")

    def fetch(self, hours: float) -> None:
        """The Mac's last fetch that worked, and a newer one that failed."""
        lines = [{"output_state": state, "time": self.ago(age).isoformat()} for state, age in (("fetched", hours), ("error", 0.5))]
        self.write(self.mac / "logs/ned-box-records-fetch.log", CUT_OFF, *map(json.dumps, lines), *NOISE)

    def cloud_copy(self, hours: float) -> None:
        """The Mac's last upload that worked, and two newer ones that didn't."""
        states = (("uploaded", hours), ("differences", 0.6), ("error", 0.5))
        lines = [{"output_state": state, "time": self.ago(age).isoformat()} for state, age in states]
        self.write(self.mac / "logs/records-cloud-copy.log", CUT_OFF, *map(json.dumps, lines), *NOISE)

    def main_sha(self) -> str:
        return run_git(self.repo, "rev-parse", "origin/main").strip()

    def merge(self, *hours: float) -> None:
        """Add commits to origin/main. Each was written long before it was merged."""
        for age in hours:
            dates = {"GIT_AUTHOR_DATE": self.ago(age + 100).isoformat(), "GIT_COMMITTER_DATE": self.ago(age).isoformat()}
            commit = run_git(self.repo, "commit-tree", "-p", "origin/main", "-m", "merged", "origin/main^{tree}", **dates).strip()
            run_git(self.repo, "update-ref", "refs/remotes/origin/main", commit)

    def tests_run(self, hours: float, sha: str) -> None:
        self.write(self.all_tests, json.dumps({"started_at": self.ago(hours).isoformat(), "main_sha": sha}))

    def not_told(self, job: str, hours: float) -> str:
        return f"{self.ago_in_local_time(hours)} {job} not told: the send's exit code was 2"

    def job_failures(self, *hours: float, other_job: tuple[float, ...] = (), told: float | None = None) -> None:
        """Failures of nn-job-0 and of nn-job-1 that weren't told, one of nn-job-0 that was, the oldest first, and lines that are no problem."""
        lines = [(age, self.not_told("nn-job-0", age)) for age in hours] + [(age, self.not_told("nn-job-1", age)) for age in other_job]
        if told is not None:
            lines.append((told, f"{self.ago_in_local_time(told)} nn-job-0 told"))
        not_told = [line for _, line in sorted(lines, reverse=True)]
        self.write(self.own / "job-failures.log", *not_told, f"{self.ago_in_local_time(1)} nn-other failed", f"{self.ago_in_local_time(1)} nn-other told")

    def save_errors(self, *hours: float) -> None:
        """Errors whose text goes on over more lines."""
        errors = [f"{self.ago(age).isoformat()} some-session some-call CalledProcessError: git\nfatal: no such commit\n" for age in hours]
        self.write(self.own / "session_state_save_errors.log", *errors)

    def apt_stamp(self, name: str, hours: float) -> None:
        self.write(self.apt_stamps / name)
        os.utime(self.apt_stamps / name, (self.ago(hours).timestamp(),) * 2)

    def restart_pending(self, hours: float, *packages: str) -> None:
        """A restart has been pending for this long. The last package that needs it wrote the file again an hour ago."""
        self.restart_mark_made = self.ago(hours)
        self.write(self.restart_mark, "*** System restart required ***")
        os.utime(self.restart_mark, (self.ago(1).timestamp(),) * 2)
        package_list = self.restart_mark.with_name("reboot-required.pkgs")
        package_list.unlink(missing_ok=True)
        if packages:
            self.write(package_list, *packages)

    def refresh(self) -> None:
        """Everything has run, each job as long ago as it may."""
        self.sweep(3 - A_BIT)
        self.digest(3 - A_BIT)
        self.moments(24 - A_BIT)
        self.btrbk_success(2 - A_BIT)
        self.snapshot(12 - A_BIT)
        self.mac_status(24 - A_BIT)
        self.push(24 - A_BIT)
        self.fetch(24 - A_BIT)
        self.cloud_copy(24 - A_BIT)
        self.tests_run(100, self.main_sha())  # main hasn't changed since
        self.job_failures(WEEK_OF_HOURS + A_BIT)
        self.save_errors(WEEK_OF_HOURS + A_BIT)
        self.apt_stamp("update-success-stamp", 3 * 24 - A_BIT)
        self.apt_stamp("upgrade-stamp", 3 * 24 - A_BIT)
        self.restart_pending(WEEK_OF_HOURS - A_BIT, "libc6")
        self.timers = {"nn-sweep.timer": A_BIT - 1, "nn-digest.timer": 20, "reminder.timer": None, "nn-of-another-repo.timer": None}
        source = self.repo / "src/nn/operations"
        for folder in (source / "sweep", self.units):
            self.write(folder / "nn-sweep.timer", "[Timer]")
            self.write(folder / "nn-sweep.service", "[Service]")
        self.write(source / "digest/deeper/nn-digest.timer", "[Timer]")  # its file isn't installed, which is no problem of its own
        self.write(source / "NN_job.conf", "[Service]")
        for name in ("nn-push", "nn-mac-programs-update", "nn-instructions-drift-check"):  # all are loaded
            self.add_mac_job(name)
        self.write(self.units / "nn-.service.d/NN_job.conf", "[Service]")
        self.write(self.units / "other.service", "[Service]")

    def add_code(self, function: str, *names: str, file: str = "code.py") -> None:
        """Add copies of a function, each with a name of its own."""
        path = self.repo / file
        old = path.read_text() if path.exists() else ""
        self.write(path, old + "".join(f"\n\ndef {name}(given):{FUNCTIONS[function]}" for name in names))
        run_git(self.repo, "add", file)

    def add_block(self) -> None:
        """Add one more repeat: like statements in two functions that are otherwise different."""
        row = "".join(f'    given.add_argument("--{name}", help="{name}")\n' for name in "abcdefghi")
        reads = f"def read_options(given):\n{row}    return given.parse_args()\n"
        prints = f"def print_help(given):\n    with given.path.open() as text:\n        given.epilog = text.read()\n{row}    given.print_help()\n"
        self.write(self.repo / "block.py", f"{reads}\n\n{prints}")
        run_git(self.repo, "add", "block.py")

    def add_project(self, name: str, judge: str, *functions: str) -> Path:
        """Add a project to projects.json, with a checkout that has one repeat in code for each function, and as many in tests."""
        repo = self.home / "Projects" / name
        shutil.copytree(self.repo, repo)
        for file in ("code.py", "tests/a.py"):
            self.write(repo / file, *[f"def {function}_{copy}(given):{FUNCTIONS[function]}" for function in functions for copy in "ab"])
        run_git(repo, "add", ".")
        self.judges[name] = judge
        projects = {each: {"repo": f"Projects/{each}", "typescript": None, "judge": its_judge} for each, its_judge in self.judges.items()}
        self.write(self.own / "repeated_code_find/projects.json", json.dumps(projects))
        return repo

    def find_repeats(self, *arguments: str) -> list[dict[str, Any]]:
        """The groups that repeated_code_find lists as due."""
        run_repeated_code_find_cli(["list", *arguments], home=self.home, now=lambda: self.now)
        groups: list[dict[str, Any]] = json.loads(self.capsys.readouterr().out)["groups"]
        return groups

    def next_round_at(self) -> datetime:
        run_repeated_code_find_cli(["list"], home=self.home, now=lambda: self.now)
        return datetime.fromisoformat(json.loads(self.capsys.readouterr().out)["next_round_at"])

    def judge(self, verdict: str, *arguments: str, groups: int | None = None) -> None:
        """A round of repeated_code_find: judge the first groups, or all."""
        verdicts = [{"group": group["group"], "verdict": verdict, "reason": "They change apart."} for group in self.find_repeats(*arguments)[:groups]]
        self.write(self.home / "verdicts.json", json.dumps(verdicts))
        code = run_repeated_code_find_cli(["record_verdicts", str(self.home / "verdicts.json"), *arguments], home=self.home, now=lambda: self.now)
        assert code == 0, self.capsys.readouterr()
        self.capsys.readouterr()

    def add_worktree(self, name: str) -> None:
        """Add a worktree and delete its folder."""
        folder = self.home / name
        run_git(self.repo, "worktree", "add", "--quiet", "--detach", str(folder))
        (folder / ".git").unlink()
        folder.rmdir()

    def run(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[Any]:
        sends = SENDER_MODULE in command
        program = "send" if sends else Path(command[0]).name
        if sends:
            assert command[command.index("--from") + 1] == "maintenance-jobs-check"
            receiver = command[command.index("--to") + 1]
            assert receiver not in self.messages
            assert receiver != "nn-leader" or "--can_wait" in command  # a program reaches nn-leader only so
            self.messages[receiver] = options["input"]
            program = f"send to {receiver}" if f"send to {receiver}" in self.failures else program
        if "apt-daily-upgrade.service" in command and "updates" in self.failures:
            program = "updates"
        failure = self.failures.get("prune" if "prune" in command and "prune" in self.failures else program)
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return subprocess.CompletedProcess(command, *failure, "it failed")
        if sends:
            return subprocess.CompletedProcess(command, 0, json.dumps({"kept" if "--can_wait" in command else "sent": [receiver]}), "")
        if program == "canonical-livepatch":
            assert command == ["/snap/bin/canonical-livepatch", "kernel-upgrade-required"]
            return subprocess.CompletedProcess(command, self.livepatch_exit_code, "", "")
        if program == "stat":
            assert "--format=%W" in command and str(self.restart_mark) in command
            return subprocess.CompletedProcess(command, 0, f"{int(self.restart_mark_made.timestamp())}\n", "")
        if "apt-daily-upgrade.service" in command:
            assert command[:2] == ["systemctl", "show"] and {"--property=Result", "--value"} <= set(command)
            assert "--user" not in command  # it is the system's service, and --user says success for one that it doesn't know
            return subprocess.CompletedProcess(command, 0, f"{self.updates_result}\n", "")
        if program == "systemctl":
            assert "--user" in command
            if "show" in command:
                assert {"--property=SubState", "--value"} <= set(command)
                if show_failure := self.failures.get("show"):
                    assert isinstance(show_failure, tuple)
                    return subprocess.CompletedProcess(command, *show_failure, "it failed")
                return subprocess.CompletedProcess(command, 0, "running\n" if self.running & set(command) else "waiting\n", "")
            assert "list-timers" in command and "--output=json" in command
            listed = [{"next": None if left is None else round(self.ago(-left).timestamp() * 1e6), "unit": unit} for unit, left in self.timers.items()]
            listed += [{"next": 0, "unit": unit} for unit in self.next_run_is_0]
            return subprocess.CompletedProcess(command, 0, json.dumps(listed), "")
        assert program == "git"
        options.pop("check", None)
        return subprocess.run(command, check=False, **options)

    def files(self) -> dict[Path, bytes]:
        """Every file but the check's own memory."""
        return {path: path.read_bytes() for path in self.home.rglob("*") if path.is_file() and path != self.told}

    def check(self, *arguments: str) -> tuple[int, dict[str, Any]]:
        """Run the command. It must mend nothing, and each new problem must be in the one message to the agent that it is for."""
        self.messages = {}
        before, told = self.files(), self.told.read_bytes() if self.told.exists() else None
        paths = CheckPaths(home=self.home, btrbk_log=self.btrbk, timeshift_logs=self.timeshift, apt_stamps=self.apt_stamps, restart_mark=self.restart_mark)
        code = run_maintenance_jobs_check_cli(list(arguments), paths=paths, now=self.now, run=self.run)
        output = read_command_output("maintenance_jobs_check", code, *self.capsys.readouterr())
        assert self.files() == before
        if "new_problems" in output:
            assert set(output["new_problems"]) <= set(output["problems"])
            receivers = {problem: self.receiver(problem) for problem in output["new_problems"]}
            assert set(self.messages) == (set() if arguments else set(receivers.values()))
            for receiver, message in self.messages.items():
                assert {problem for problem in receivers if problem in message} == {problem for problem in receivers if receivers[problem] == receiver}
        if code != 2:
            assert ("planned_actions" in output) == bool(arguments)
            assert bool(output.get("planned_actions")) == (bool(arguments) and output["changed"])
            assert all(isinstance(action, str) and action for action in output.get("planned_actions", []))
        if arguments or (code == 2 and not self.one_send_fails()):
            assert (self.told.read_bytes() if self.told.exists() else None) == told
        return code, output

    def receiver(self, problem: str) -> str:
        """Whom a problem is for. A part that can't be looked at is for maintenance_manager, also if it is about a restart."""
        for project, judge in self.judges.items():
            if project in problem:
                return judge
        if ROUND_FOR_TESTS in problem:
            return "test_systems_manager"
        restart_was_read = " restart" in problem and "stat" not in self.failures and "ivepatch" not in problem
        kernel_was_read = "ivepatch" in problem and self.livepatch_exit_code == 0 and "canonical-livepatch" not in self.failures
        return "nn-leader" if restart_was_read or kernel_was_read else "maintenance_manager"

    def one_send_fails(self) -> bool:
        return any(program.startswith("send to ") for program in self.failures)

    def new_problems(self) -> list[str]:
        code, output = self.check()
        assert (code, output["output_state"]) == ((1, "posted") if output["new_problems"] else (0, "nothing_new"))
        return output["new_problems"]


@pytest.fixture(scope="module")
def NN_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A Git repo whose origin/main is its one commit. Each test gets a copy."""
    repo = tmp_path_factory.mktemp("NN_template")
    run_git(repo, "init", "--quiet")
    run_git(repo, "commit", "--quiet", "--allow-empty", "-m", "first")
    run_git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


@pytest.fixture
def box(tmp_path: Path, capsys: pytest.CaptureFixture[str], NN_template: Path) -> NedBox:
    return NedBox(tmp_path, capsys, NN_template)


def test_when_every_job_ran_within_its_limit_nothing_is_said(box: NedBox) -> None:
    code, output = box.check()
    assert (code, output) == (0, {"output_state": "nothing_new", "dry_run": False, "changed": False, "problems": [], "new_problems": []})
    box.merge(6 - A_BIT, 1)  # the tests of these commits aren't late yet
    (box.own / "job-failures.log").unlink()
    (box.own / "session_state_save_errors.log").unlink()
    box.restart_pending(1)  # without a list of packages
    box.restart_mark.unlink()
    box.livepatch_exit_code = 2
    box.timers = {"nn-sweep.timer": None}  # systemd gives a timer no next run while its job runs
    box.next_run_is_0 = {"nn-digest.timer"}
    box.running = {"nn-sweep.timer", "nn-digest.timer"}
    assert box.new_problems() == []


# What is wrong, and words that the one problem must have.
PROBLEMS: dict[str, tuple[Callable[[NedBox], object], str]] = {
    "a timer that isn't listed": (lambda box: box.timers.pop("nn-digest.timer"), "nn-digest.timer"),
    "a timer without a next run": (lambda box: box.timers.update({"nn-sweep.timer": None}), "nn-sweep.timer"),
    "a timer whose next run is 0": (lambda box: (box.timers.pop("nn-digest.timer"), box.next_run_is_0.add("nn-digest.timer")), "nn-digest.timer"),
    "a timer whose run is overdue": (lambda box: box.timers.update({"nn-sweep.timer": -1 - A_BIT}), "nn-sweep.timer"),
    "another timer installed": (lambda box: box.write(box.units / "nn-sweep.timer", "[Timer]", "# old"), "nn-sweep.timer"),
    "another service installed": (lambda box: box.write(box.units / "nn-sweep.service", "[Service]", "# old"), "nn-sweep.service"),
    "other settings in a folder": (lambda box: box.write(box.units / "nn-.service.d/NN_job.conf", "# old"), "NN_job.conf"),
    "an old sweep": (lambda box: box.sweep(3 + A_BIT), "transcript-sweep.jsonl"),
    "no sweep": (lambda box: (box.own / "transcript-sweep.jsonl").unlink(), "transcript-sweep.jsonl"),
    "a late digest": (lambda box: box.digest(3 + A_BIT), "failed-calls-digest.jsonl"),
    "old moments": (lambda box: box.moments(24 + A_BIT), "moments.jsonl"),
    "an old btrbk success": (lambda box: box.btrbk_success(2 + A_BIT), "btrbk"),
    "no digest": (lambda box: (box.own / "failed-calls-digest.jsonl").unlink(), "failed-calls-digest.jsonl"),
    "a log with only a late search for signs": (lambda box: box.digest(None, signs=27 + A_BIT), "failed-calls-digest.jsonl"),
    "a late search for signs": (lambda box: box.late_signs(27 + A_BIT), "signs"),
    "no search for signs": (lambda box: box.late_signs(None), "signs"),
    "no moments": (lambda box: shutil.rmtree(box.state / "agent_temp_files_kept"), "moments.jsonl"),
    "no snapshot": (lambda box: shutil.rmtree(box.timeshift), "imeshift"),
    "no fetch": (lambda box: (box.mac / "logs/ned-box-records-fetch.log").unlink(), "ned-box-records-fetch.log"),
    "no cloud copy": (lambda box: (box.mac / "logs/records-cloud-copy.log").unlink(), "The Mac's last good cloud copy (records-cloud-copy.log)"),
    "no btrbk log": (lambda box: box.btrbk.unlink(), "btrbk"),
    "an old snapshot": (lambda box: (shutil.rmtree(box.timeshift), box.snapshot(12 + A_BIT)), "imeshift"),
    "an old Mac status": (lambda box: box.mac_status(24 + A_BIT), "mac-status.txt"),
    "an old fetch of the pages": (lambda box: box.mac_status(1, pages=24 + A_BIT), "NN-pages"),
    "an old fetch of the closed pages": (lambda box: box.mac_status(1, closed_pages=24 + A_BIT), "NN-closed-pages"),
    "no fetch of the pages": (lambda box: box.mac_status(1, pages=None), "NN-pages"),
    "no fetch of the closed pages": (lambda box: box.mac_status(1, closed_pages=None), "NN-closed-pages"),
    "an old push": (lambda box: box.push(24 + A_BIT), "mac-transcripts-push.log"),
    "an old fetch": (lambda box: box.fetch(24 + A_BIT), "ned-box-records-fetch.log"),
    "an old cloud copy": (lambda box: box.cloud_copy(24 + A_BIT), "The Mac's last good cloud copy (records-cloud-copy.log)"),
    "main not tested": (lambda box: box.merge(6 + A_BIT, 1), "test"),
    "no test log": (lambda box: box.all_tests.unlink(), "test"),
    "a failure not told": (lambda box: box.job_failures(WEEK_OF_HOURS - A_BIT), "nn-job-0"),
    "errors of the hook": (lambda box: box.save_errors(WEEK_OF_HOURS - A_BIT, 1), "session_state_save_errors.log"),
    "a job of the Mac failed": (lambda box: box.mac_status(1, exit_code=1), "com.nedsnodes.nn-mac-programs-update"),
    "a job of the Mac was killed": (lambda box: box.mac_status(1, exit_code=-9), "com.nedsnodes.nn-mac-programs-update"),
    "the Mac's drift check failed": (lambda box: box.mac_status(1, drift_check_exit_code=2), "com.nedsnodes.nn-instructions-drift-check"),
    # Its name is the beginning of a loaded job's name.
    "a job of the Mac isn't loaded": (lambda box: box.add_mac_job("nn-mac-programs"), "com.nedsnodes.nn-mac-programs"),
    "the Mac's launchctl failed": (lambda box: box.mac_status(1, launchctl_works=False), "unknown"),
    "the Mac's NN isn't updated": (lambda box: box.push(1, "a merge conflict"), "a merge conflict"),
    "a worktree is gone": (lambda box: box.add_worktree("gone"), "worktree"),
    "the system's updates failed": (lambda box: setattr(box, "updates_result", "exit-code"), "apt-daily-upgrade"),
    "old lists of updates": (lambda box: box.apt_stamp("update-success-stamp", 3 * 24 + A_BIT), "update-success-stamp"),
    "no lists of updates": (lambda box: (box.apt_stamps / "update-success-stamp").unlink(), "update-success-stamp"),
    "old updates": (lambda box: box.apt_stamp("upgrade-stamp", 3 * 24 + A_BIT), "upgrade-stamp"),
    "no updates": (lambda box: (box.apt_stamps / "upgrade-stamp").unlink(), "upgrade-stamp"),
    "a restart is pending": (lambda box: box.restart_pending(WEEK_OF_HOURS + A_BIT), "restart"),
    "only the kernel needs a restart": (lambda box: (box.restart_mark.unlink(), setattr(box, "livepatch_exit_code", 0)), "ivepatch"),
}


@pytest.mark.parametrize(("break_it", "words"), PROBLEMS.values(), ids=PROBLEMS.keys())
def test_each_kind_of_problem_is_told_once(box: NedBox, break_it: Callable[[NedBox], object], words: str) -> None:
    break_it(box)
    [problem] = box.new_problems()
    assert words in problem
    assert box.new_problems() == []


# What can't be looked at, and a word that names it.
UNREADABLE: dict[str, tuple[Callable[[NedBox], object], str]] = {
    "timers that aren't JSON": (lambda box: box.failures.update({"systemctl": (0, "no JSON")}), "timer"),
    "systemctl fails": (lambda box: box.failures.update({"systemctl": (1, "")}), "timer"),
    "systemctl hangs": (lambda box: box.failures.update({"systemctl": subprocess.TimeoutExpired("systemctl", 60)}), "timer"),
    "systemctl can't show a timer": (lambda box: (box.timers.update({"nn-sweep.timer": None}), box.failures.update({"show": (1, "")})), "timer"),
    "no git": (lambda box: box.failures.update({"git": FileNotFoundError("git")}), "worktree"),
    "git worktree prune fails": (lambda box: box.failures.update({"prune": (1, "")}), "worktree"),
    "no Mac status": (lambda box: (box.mac / "mac-status.txt").unlink(), "mac-status.txt"),
    "a Mac status without a time": (lambda box: box.write(box.mac / "mac-status.txt", "nothing"), "mac-status.txt"),
    "a test log that isn't JSON": (lambda box: box.write(box.all_tests, "{half"), "test"),
    "tests of a commit that isn't in NN": (lambda box: box.tests_run(1, "0" * 40), "test"),
    "a push log without a JSON line": (lambda box: box.write(box.mac / "logs/mac-transcripts-push.log", *NOISE), "mac-transcripts-push.log"),
    "a push log whose last line is cut off": (lambda box: box.cut_off_push(), "mac-transcripts-push.log"),
    "no push log": (lambda box: (box.mac / "logs/mac-transcripts-push.log").unlink(), "mac-transcripts-push.log"),
    "code that isn't Python": (lambda box: box.add_code("orders", "a", "(", file="broken.py"), "broken.py"),
    "a digest that isn't JSON": (lambda box: box.write(box.own / "failed-calls-digest.jsonl", "{half"), "failed-calls-digest.jsonl"),
    "systemctl can't show the updates": (lambda box: box.failures.update({"updates": (1, "")}), "apt-daily-upgrade"),
    "stat fails": (lambda box: box.failures.update({"stat": (1, "")}), "reboot-required"),
    "Livepatch fails": (lambda box: setattr(box, "livepatch_exit_code", 3), "ivepatch"),
    "no Livepatch": (lambda box: box.failures.update({"canonical-livepatch": FileNotFoundError("canonical-livepatch")}), "ivepatch"),
    "a sweep that isn't JSON": (lambda box: box.write(box.own / "transcript-sweep.jsonl", "{half"), "transcript-sweep.jsonl"),
}


@pytest.mark.parametrize(("break_it", "name"), UNREADABLE.values(), ids=UNREADABLE.keys())
def test_what_cannot_be_looked_at_is_a_problem_and_the_rest_is_still_checked(box: NedBox, break_it: Callable[[NedBox], object], name: str) -> None:
    break_it(box)
    alone = box.check("--dry-run")[1]["problems"]
    assert any(name in problem for problem in alone), alone
    timers_are_readable = not {"systemctl", "show"} & box.failures.keys()
    if timers_are_readable:
        box.timers.pop("nn-digest.timer")
    box.btrbk_success(5)
    box.apt_stamp("upgrade-stamp", 100)
    if name != "ivepatch":
        box.livepatch_exit_code = 0
    box.fetch(50)
    box.add_worktree("gone")
    if name != "mac-status.txt":
        box.mac_status(1, exit_code=3)
    together = box.new_problems()
    assert set(alone) <= set(together)
    others = ["btrbk", "ned-box-records-fetch.log", "upgrade-stamp", "ivepatch"]
    others += ["nn-digest.timer"] if timers_are_readable else []
    others += [] if {"git", "prune"} & box.failures.keys() else ["worktree"]
    others += [] if name == "mac-status.txt" else ["nn-mac-programs-update"]
    assert [words for words in others if not any(words in problem for problem in together)] == [], together


@pytest.mark.parametrize(
    ("status", "name"), [("launchd:\nunknown (launchctl failed)", "unknown"), ("nothing", "mac-status.txt")], ids=["launchctl failed", "no time"]
)
def test_when_the_macs_status_is_no_use_its_push_log_is_still_looked_at(box: NedBox, status: str, name: str) -> None:
    box.write(box.mac / "mac-status.txt", f"time: {box.ago_in_local_time(1)}" if name == "unknown" else "", status)
    box.push(1, "a merge conflict", "no network")
    problems = box.new_problems()
    assert any(name in problem for problem in problems)
    assert [sum(words in problem for problem in problems) for words in ("a merge conflict", "no network", "an old reason")] == [1, 1, 0]


@pytest.mark.parametrize(("damaged", "other"), [("job-failures.log", "session_state_save_errors.log"), ("session_state_save_errors.log", "nn-job-0")])
def test_when_one_log_of_errors_cannot_be_read_the_other_is_still_looked_at(box: NedBox, damaged: str, other: str) -> None:
    box.job_failures(2)
    box.save_errors(2)
    (box.own / damaged).unlink()
    (box.own / damaged).mkdir()
    problems = box.new_problems()
    assert [sum(name in problem for problem in problems) for name in (damaged, other)] == [1, 1]


def test_without_the_macs_status_none_of_its_jobs_is_called_not_loaded(box: NedBox) -> None:
    (box.mac / "mac-status.txt").unlink()
    problems = box.new_problems()
    assert problems and all("mac-status.txt" in problem and "com.nedsnodes" not in problem for problem in problems)


def test_for_a_job_of_the_mac_whose_log_is_not_on_ned_box_the_problem_names_nn_leader(box: NedBox) -> None:
    box.mac_status(1, exit_code=2)
    [problem] = box.new_problems()
    assert "nn-leader" in problem


def test_a_problem_is_told_again_after_a_week_or_when_it_comes_back(box: NedBox) -> None:
    told = []
    for day in range(9):
        box.refresh()
        box.digest(30 + 24 * day)  # it stays stopped, and its age grows
        box.timers["nn-sweep.timer"] = -5 - 24 * day
        if day == 4:
            box.timers["nn-sweep.timer"] = 1  # mended, for one day
        box.apt_stamp("upgrade-stamp", 80 + 24 * day)
        problems = box.new_problems()
        told.append([name for name in ("digest", "nn-sweep", "upgrade-stamp") if any(name in problem for problem in problems)])
        assert len(box.check()[1]["problems"]) == (2 if day == 4 else 3)
        box.now += DAY + timedelta(minutes=1)
    assert told == [["digest", "nn-sweep", "upgrade-stamp"], [], [], [], [], ["nn-sweep"], [], ["digest", "upgrade-stamp"], []]


def test_what_is_told_together_and_what_apart(box: NedBox) -> None:
    box.job_failures(WEEK_OF_HOURS - 1, 30, 2, other_job=(5,))
    box.save_errors(5)
    box.add_worktree("one")
    problems = box.new_problems()
    assert len(problems) == 4
    [problem] = [problem for problem in problems if "nn-job-0" in problem]
    last = box.not_told("nn-job-0", 2)
    assert last in problem and re.search(r"\b3\b", problem.replace(last, "")), problem
    box.now += timedelta(hours=2)
    box.refresh()
    box.job_failures(WEEK_OF_HOURS + 1, 32, 4, other_job=(7,))
    box.save_errors(7)
    assert box.new_problems() == []  # the oldest line doesn't count any more, but none was added
    box.job_failures(WEEK_OF_HOURS + 1, 32, 4, 1, other_job=(7,))
    box.save_errors(7, 1)
    box.add_worktree("two")
    problems = box.new_problems()
    assert sorted("nn-job-0" in problem for problem in problems) == [False, True]
    assert sum("session_state_save_errors.log" in problem for problem in problems) == 1


def test_failures_from_before_a_job_was_told_do_not_count(box: NedBox) -> None:
    box.job_failures(30, 20, other_job=(25,))
    assert len(box.new_problems()) == 2
    box.job_failures(30, 20, other_job=(25,), told=10)
    [problem] = box.check()[1]["problems"]
    assert "nn-job-1" in problem
    box.job_failures(30, 20, 5, other_job=(25,), told=10)
    [problem] = box.new_problems()
    last = box.not_told("nn-job-0", 5)
    assert last in problem and not re.search(r"\b3\b", problem.replace(last, "")), problem


@pytest.mark.parametrize("failing", ["maintenance_manager", "nn-leader"])
def test_a_restart_is_told_to_nn_leader_alone_in_one_message(box: NedBox, failing: str) -> None:
    box.digest(30)
    box.livepatch_exit_code = 0
    box.restart_pending(WEEK_OF_HOURS + 12, "linux-base", "libc6", "linux-base")  # made on the 21st in UTC, and on the 20th in Pacific time
    box.failures[f"send to {failing}"] = (2, "")
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (2, "error", True) and output["reasons"]
    assert set(box.messages) == {"maintenance_manager", "nn-leader"}
    message = box.messages["nn-leader"]
    assert [message.count(package) for package in ("linux-base", "libc6")] == [1, 1]
    assert re.search(r"\b20\b", message) and not re.search(r"\b21\b", message), message
    box.failures.clear()
    assert len(box.new_problems()) == (2 if failing == "nn-leader" else 1)
    assert set(box.messages) == {failing}
    box.restart_pending(WEEK_OF_HOURS + 12, "linux-base", "libc6", "linux-base", "dbus")
    assert box.new_problems() == []  # one more package is no new problem


@pytest.mark.parametrize(
    "failure", [(1, "{}"), (2, ""), subprocess.TimeoutExpired("send", 60), FileNotFoundError("send")], ids=["refused", "error", "hangs", "missing"]
)
def test_problems_that_could_not_be_told_are_told_at_the_next_run(box: NedBox, failure: Exception | tuple[int, str]) -> None:
    box.digest(30)
    assert len(box.new_problems()) == 1
    box.job_failures(2)
    box.fetch(40)
    box.failures["send"] = failure
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (2, "error", True) and output["reasons"]
    box.failures.clear()
    assert len(box.new_problems()) == 2
    assert box.new_problems() == []


def test_changed_says_whether_a_problem_was_told_or_forgotten(box: NedBox) -> None:
    box.digest(30)
    assert box.check()[1]["changed"] is True
    assert box.check()[1]["changed"] is False
    box.digest(1)
    assert box.check("--dry-run")[1]["changed"] is True
    assert box.check()[1]["changed"] is True
    assert box.check()[1]["changed"] is False


def test_a_dry_run_only_says_what_a_real_run_would_do(box: NedBox) -> None:
    box.digest(30)
    box.failures["send"] = (2, "")  # it isn't called
    code, dry = box.check("--dry-run")
    assert (code, dry["output_state"], dry["dry_run"], dry["changed"]) == (1, "posted", True, True)
    del dry["planned_actions"]
    assert not box.told.exists() and not box.messages
    box.failures.clear()
    assert box.check() == (1, dry | {"dry_run": False})
    assert box.check("--dry-run")[0] == 0


@pytest.mark.parametrize("content", ["{half", "[]"])
def test_a_damaged_memory_is_an_error_and_nothing_is_sent(box: NedBox, content: str) -> None:
    box.digest(30)
    box.write(box.told, content)
    for arguments in ((), ("--dry-run",)):
        code, output = box.check(*arguments)
        assert (code, output["output_state"]) == (2, "error") and str(box.told) in " ".join(output["reasons"])
        assert box.messages == {}


def check_round(box: NedBox, due: int, *, is_told: bool) -> None:
    """How many repeats are due, and whether that makes a round due. Only the problem's count and command are looked at."""
    assert sum(len(group["repeats"]) for group in box.find_repeats()) == due
    problems = box.new_problems()
    assert len(problems) == is_told
    for problem in problems:
        assert "repeated_code_find list" in problem and re.search(rf"\b{due}\b", problem), problem


def test_a_round_is_due_when_its_time_has_come_or_after_many_new_repeats(box: NedBox) -> None:
    box.add_code("orders", "a", "b")
    check_round(box, 2, is_told=True)  # there was no round yet
    box.judge("merge")
    box.add_code("orders", "c", "d", "e")
    box.add_code("settings", "f", "g", "h")
    check_round(box, 14, is_told=False)
    box.add_block()
    check_round(box, 15, is_told=True)
    box.judge("leave_apart")
    box.add_code("orders", "l", "m", "n")
    box.refresh()
    check_round(box, 19, is_told=False)  # the round before was empty, so its wait holds
    next_round_at = box.next_round_at()
    box.now = next_round_at - timedelta(minutes=1)
    box.refresh()
    check_round(box, 19, is_told=False)
    box.now = next_round_at
    box.refresh()
    check_round(box, 19, is_told=True)


def test_many_new_repeats_in_the_tests_of_NN_wait_30_days(box: NedBox) -> None:
    box.add_code("orders", "a", "b", file="tests/a.py")
    box.judge("merge", "--tests")
    box.add_code("orders", *"cdefgh", file="tests/a.py")
    assert sum(len(group["repeats"]) for group in box.find_repeats("--tests")) >= 15
    assert box.new_problems() == []
    for wait, is_told in ((30 * DAY - timedelta(minutes=1), False), (timedelta(minutes=1), True)):
        box.now += wait
        box.refresh()
        assert [ROUND_FOR_TESTS in problem for problem in box.new_problems()] == [True] * is_told


def test_a_few_repeats_wait_until_the_ordinary_wait_is_over(box: NedBox) -> None:
    box.add_code("orders", "a", "b")
    box.add_code("settings", "c", "d")
    box.judge("leave_apart", groups=1)  # a round that is cut off leaves the first wait, 7 days
    check_round(box, 2, is_told=False)
    for wait, is_told in ((7 * DAY - timedelta(minutes=1), False), (timedelta(minutes=1), True)):
        box.now += wait
        box.refresh()
        check_round(box, 2, is_told=is_told)


def test_a_due_round_is_told_once_until_there_is_another_round(box: NedBox) -> None:
    box.add_code("orders", *"abcdef")
    box.add_code("settings", *"ghijkl")
    check_round(box, 32, is_told=True)
    box.add_code("pages", "m", "n")
    check_round(box, 34, is_told=False)  # another count is no new problem
    box.judge("merge", groups=1)
    assert len(box.find_repeats()) == 2
    [problem] = box.new_problems()
    assert ROUND_FOR_TESTS not in problem


@pytest.mark.parametrize("failing", ["maintenance_manager", "test_systems_manager"])
def test_a_due_round_for_tests_goes_to_test_systems_manager_alone(box: NedBox, failing: str) -> None:
    box.add_code("orders", "a", "b", file="tests/a__test.py")
    box.add_code("settings", "c", "d")
    box.digest(30)
    assert box.check("--dry-run")[0] == 1
    box.failures[f"send to {failing}"] = (2, "")
    code, output = box.check()
    assert (code, output["output_state"], output["changed"]) == (2, "error", True) and output["reasons"]
    assert set(box.messages) == {"maintenance_manager", "test_systems_manager"}
    for receiver, message in box.messages.items():
        program = "uv run --project ~/NN python -m nn.operations.maintenance.repeated_code_find"
        tests = " --tests" if receiver == "test_systems_manager" else ""
        commands = [line.strip() for line in message.splitlines() if program in line]
        assert commands == [f"{program} list{tests}", f"{program} record_verdicts FILE{tests}"]
    assert "failed-calls-digest.jsonl" not in box.messages["test_systems_manager"]
    box.failures.clear()
    assert len(box.new_problems()) == (2 if failing == "maintenance_manager" else 1)
    assert set(box.messages) == {failing}
    assert box.new_problems() == []
    box.judge("leave_apart", "--tests")  # a round for tests leaves the one for code as it is
    assert box.new_problems() == [] and len(box.check()[1]["problems"]) == 2


def test_a_due_round_of_another_project_goes_to_its_judge(box: NedBox) -> None:
    box.add_code("orders", "a", "b")
    box.add_project("shop", "shop_manager", "settings")
    box.add_project("garden", "shop_manager", "orders", "pages")  # two projects with one judge
    box.failures["send to shop_manager"] = (2, "")
    code, output = box.check()
    assert (code, output["output_state"], len(output["new_problems"])) == (2, "error", 5)
    program = "uv run --project ~/NN python -m nn.operations.maintenance.repeated_code_find"
    commands = [line.strip() for line in box.messages["shop_manager"].splitlines() if program in line]
    ends = {f"--project {name}{tests}" for name in ("shop", "garden") for tests in ("", " --tests")}
    expected = {frozenset(f"{program} {action} {end}".split()) for action in ("list", "record_verdicts FILE") for end in ends}
    assert len(commands) == 8 and {frozenset(command.split()) for command in commands} == expected
    assert "--project " not in box.messages["maintenance_manager"].replace("--project ~/NN", "")
    box.failures.clear()
    assert len(box.new_problems()) == 4 and set(box.messages) == {"shop_manager"}
    box.judge("leave_apart", "--project", "shop")  # the other three rounds and NN's stay due
    assert box.new_problems() == [] and len(box.check()[1]["problems"]) == 4


@pytest.mark.parametrize("broken", ["shop", "NN"])
def test_a_project_that_cannot_be_searched_does_not_hide_the_others(box: NedBox, broken: str) -> None:
    box.add_code("orders", "a", "b")
    shop = box.add_project("shop", "shop_manager", "settings")
    box.add_project("garden", "garden_manager", "pages")
    if broken == "shop":
        shutil.rmtree(shop)
    else:
        box.add_code("orders", "a", "(", file="broken.py")
    problems = box.new_problems()
    listing = [problem for problem in problems if "repeated_code_find list" in problem]
    told = {receiver: sum(box.receiver(problem) == receiver for problem in listing) for receiver in ("maintenance_manager", "shop_manager", "garden_manager")}
    assert told == {"maintenance_manager": broken != "NN", "shop_manager": 2 * (broken != "shop"), "garden_manager": 2}
    unsearched = [problem for problem in problems if problem not in listing]
    assert unsearched and {box.receiver(problem) for problem in unsearched} == {"shop_manager" if broken == "shop" else "maintenance_manager"}
    assert box.new_problems() == []


def test_a_damaged_list_of_projects_is_a_problem_for_maintenance_manager(box: NedBox) -> None:
    box.add_code("orders", "a", "b")
    box.write(box.own / "repeated_code_find/projects.json", "{half")
    problems = box.new_problems()
    assert set(box.messages) == {"maintenance_manager"}
    assert any("projects.json" in problem for problem in problems)
