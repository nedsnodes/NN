"""Once a day, look for maintenance jobs that have silently stopped, and tell maintenance_manager only what is wrong.

The failure alert of a job can't see a timer that has stopped, a log that nobody writes any more, or an alert that wasn't delivered.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import find_newest_snapshot_start
from nn.operations.maintenance.reported_items__common import read_reported_items

TOOL_NAME = "maintenance_jobs_check"
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
SENDER = "maintenance-jobs-check"
RECIPIENT = "maintenance_manager"
REPORTED_KEEP = timedelta(days=7)  # a problem that is still there is told again after this
LATE_TIMER = timedelta(hours=1)
COMMAND_TIMEOUT_S = 60
EXIT_CODES = {"nothing_new": 0, "posted": 1}

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class CheckPaths:
    home: Path = field(default_factory=Path.home)
    btrbk_log: Path = Path("/var/log/btrbk.log")
    timeshift_logs: Path = Path("/var/log/timeshift")

    @property
    def agents(self) -> Path:
        return self.home / ".local/state/nn-agents"

    @property
    def state(self) -> Path:
        return self.agents / "maintenance_manager"

    @property
    def mac_logs(self) -> Path:
        return self.agents / "mac-state/logs"

    @property
    def repo(self) -> Path:
        return self.home / "NN"

    @property
    def units(self) -> Path:
        return self.home / ".config/systemd/user"

    @property
    def reported_file(self) -> Path:
        return self.state / "maintenance-jobs-check-reported.json"


@dataclass(frozen=True)
class Problem:
    key: str  # the same as long as it is the same problem
    text: str


@dataclass(frozen=True)
class Check:
    paths: CheckPaths
    run: Runner
    now: datetime

    def find_problems(self) -> Iterator[Problem]:
        """Each part by itself, so that one that can't be done, which is a problem too, doesn't hide what the others find."""
        for part in (
            self.find_stopped_timers,
            self.find_uninstalled_files,
            self.find_old_records,
            self.find_untested_main,
            self.find_error_lines,
            self.find_mac_problems,
            self.find_stale_worktrees,
        ):
            try:
                yield from part()
            except Exception as error:  # noqa: BLE001
                name = part.__name__.removeprefix("find_").replace("_", " ")
                yield Problem(f"part {name}", f"The part of this check that looks for {name} couldn't be done ({type(error).__name__}: {error}).")

    def find_stopped_timers(self) -> Iterator[Problem]:
        listed = {timer["unit"]: timer for timer in json.loads(self._run("systemctl", "--user", "list-timers", "--all", "--output=json"))}
        for name in sorted(file.name for file in self._list_unit_files("*.timer")):
            due = (listed.get(name) or {}).get("next")
            if not due and self._run("systemctl", "--user", "show", name, "--property=SubState", "--value").strip() == "running":
                continue  # its job runs now, and systemd sets the next run only when that has ended
            if not due:
                yield Problem(f"timer {name}", f"{name} has no next run: it was stopped or never started. Find out why, and start it again.")
            elif self.now - datetime.fromtimestamp(due / 1e6, UTC) > LATE_TIMER:
                yield Problem(f"timer {name}", f"{name} should have started its job more than an hour ago, and hasn't.")

    def find_uninstalled_files(self) -> Iterator[Problem]:
        for file in self._list_unit_files("*.timer", "*.service", "NN_job.conf"):
            for installed in self.paths.units.rglob(file.name):
                # systemctl enable makes links to the installed files, which are not copies of their own.
                if installed.is_file() and not installed.is_symlink() and installed.read_bytes() != file.read_bytes():
                    yield Problem(
                        f"unit {installed}", f"{installed} isn't the same as {file}. Copy the repo's file there, and run systemctl --user daemon-reload."
                    )

    def find_old_records(self) -> Iterator[Problem]:
        paths = self.paths
        # The limit of a daily job is below 24 hours plus the time from its run to this check's, so that one missed run shows on the same day.
        records: list[tuple[str, Callable[[], datetime | None], int]] = [
            ("the last run of the transcript sweep (transcript-sweep.jsonl)", lambda: _read_last_time(paths.state / "transcript-sweep.jsonl"), 3),
            ("the last failed-calls digest (failed-calls-digest.jsonl)", lambda: _read_last_time(paths.state / "failed-calls-digest.jsonl"), 24),
            ("the last state that session_state_save_hook saved (moments.jsonl)", self._find_last_moment, 24),
            (f"the last hourly snapshot that succeeded ({paths.btrbk_log})", lambda: _find_time(paths.btrbk_log, r"^(\S+) finished success"), 2),
            (f"the start of Timeshift's newest finished snapshot ({paths.timeshift_logs})", lambda: find_newest_snapshot_start(paths.timeshift_logs), 12),
            ("the Mac's status file (mac-status.txt)", lambda: _find_time(paths.agents / "mac-state/mac-status.txt", r"^time: (\S+ \S+)"), 24),
            ("the Mac's last push of its files (mac-transcripts-push.log)", lambda: _read_last_time(paths.mac_logs / "mac-transcripts-push.log"), 24),
            (
                "the Mac's last fetch of ned-box's records (ned-box-records-fetch.log)",
                lambda: _read_last_time(paths.mac_logs / "ned-box-records-fetch.log"),
                24,
            ),
        ]
        for what, find_time, hours in records:
            try:
                at = find_time()
            except Exception as error:  # noqa: BLE001 - a damaged file mustn't hide the other records
                yield Problem(f"unreadable {what}", f"The time of {what} couldn't be read ({type(error).__name__}: {error}).")
                continue
            if at is None or self.now - at > timedelta(hours=hours):
                when = f"is from {at.isoformat(timespec='minutes')}" if at else "wasn't found"
                yield Problem(f"record {what}", f"{what[0].upper()}{what[1:]} {when}. It should be at most {hours} hours old.")

    def _find_last_moment(self) -> datetime | None:
        times = [file.stat().st_mtime for file in self.paths.agents.glob("agent_temp_files_kept/session_*/moments.jsonl")]
        return datetime.fromtimestamp(max(times), UTC) if times else None

    def find_untested_main(self) -> Iterator[Problem]:
        last = _read_last_line(self.paths.home / ".local/state/NN_logs/test_systems/all_tests.jsonl")
        head = self._run("git", "-C", str(self.paths.repo), "rev-parse", "origin/main").strip()
        if last["main_sha"] != head and self.now - _read_time(last["started_at"]) > timedelta(hours=24):
            yield Problem("all tests", f"All tests ran last on {last['started_at']}, and main has new commits since. Tell test_systems_manager.")

    def find_error_lines(self) -> Iterator[Problem]:
        failures, errors = self.paths.state / "job-failures.log", self.paths.state / "session_state_save_errors.log"
        for line in _read_lines(failures):
            if "not told" in line and self._is_new(line[:19]):
                text = f"An alert may have reached nobody. See whether its cause was dealt with, and if not, treat it as if it had arrived: {line[:300]}"
                yield Problem(f"not told {line[:80]}", text)
        new = [line for line in _read_lines(errors) if self._is_new(line.split()[0])]
        if new:
            yield Problem(f"state errors {new[-1][:80]}", f"{errors} has {len(new)} lines of the last {REPORTED_KEEP.days} days. The last one: {new[-1][:300]}")

    def find_mac_problems(self) -> Iterator[Problem]:
        for line in _read_lines(self.paths.agents / "mac-state/mac-status.txt"):
            if line.startswith("unknown"):
                yield Problem("mac launchd", f"The Mac couldn't say how its jobs ran: {line[:300]}")
            fields = line.split("\t")
            if len(fields) == 3 and fields[2].startswith("com.nedsnodes.") and fields[1] == "2":
                log = f"Read its log in {self.paths.mac_logs}, or if it isn't copied there, ask nn-leader, who works on the Mac, to read it."
                yield Problem(f"mac job {fields[2]}", f"The last run of the Mac's job {fields[2]} ended with exit code 2. {log}")
        push = _read_last_line(self.paths.mac_logs / "mac-transcripts-push.log")
        if push.get("nn_update") == "failed":
            reasons = "; ".join(push.get("reasons") or ["it gave no reason"])
            yield Problem("mac NN update", f"The Mac's ~/NN isn't updated any more: {reasons[:300]}")

    def find_stale_worktrees(self) -> Iterator[Problem]:
        done = self.run(["git", "-C", str(self.paths.repo), "worktree", "prune", "--dry-run", "-v"], **_RUN_OPTIONS)
        if stale := [line for line in (done.stdout + done.stderr).splitlines() if line.startswith("Removing ")]:
            text = f"Git still lists {len(stale)} worktrees whose folder is gone. Run git -C ~/NN worktree prune. The first: {stale[0][:200]}"
            yield Problem("stale worktrees", text)

    def _is_new(self, time: str) -> bool:
        """Whether a line is recent enough to be told. As long as a told problem is remembered, so that a line is told once, and a failed message again."""
        return self.now - _read_time(time) < REPORTED_KEEP

    def _list_unit_files(self, *patterns: str) -> list[Path]:
        return sorted(file for pattern in patterns for file in (self.paths.repo / "src/nn").rglob(pattern) if file.name.startswith(("nn-", "NN_job")))

    def _run(self, *command: str) -> str:
        done = self.run(list(command), **_RUN_OPTIONS)
        if done.returncode != 0:
            raise RuntimeError(f"{' '.join(command)} failed (exit {done.returncode}): {done.stderr.strip()[-300:]}")
        return done.stdout


_RUN_OPTIONS: dict[str, Any] = {"capture_output": True, "text": True, "timeout": COMMAND_TIMEOUT_S, "check": False}


def _read_lines(file: Path) -> list[str]:
    return [line for line in file.read_text(encoding="utf-8").splitlines() if line.strip()] if file.exists() else []


def _read_last_line(file: Path) -> dict[str, Any]:
    lines = _read_lines(file)
    if not lines:
        raise ValueError(f"{file} is missing or empty")
    return json.loads(lines[-1])


def _read_last_time(file: Path) -> datetime | None:
    """The time in the last line of JSON that has one: a run that failed early has none."""
    for line in reversed(_read_lines(file)):
        if line.startswith("{") and (time := json.loads(line).get("time")):
            return _read_time(time)
    return None


def _find_time(file: Path, pattern: str) -> datetime | None:
    """The time in the last line that the pattern finds."""
    times = re.findall(pattern, file.read_text(encoding="utf-8"), re.MULTILINE) if file.exists() else []
    return _read_time(times[-1]) if times else None


def _read_time(text: str) -> datetime:
    """A time without a zone is in this machine's own, which is the Mac's too."""
    return datetime.fromisoformat(text).astimezone(UTC)


def run_maintenance_jobs_check(check: Check, dry_run: bool) -> dict[str, Any]:
    problems = list(check.find_problems())
    reported = read_reported_items(check.paths.reported_file, check.now, REPORTED_KEEP)
    new = [problem for problem in problems if problem.key not in reported]
    keys = {problem.key for problem in problems}
    remembered = {key: when for key, when in reported.items() if key in keys}  # one that is gone is told at once if it comes back
    output: dict[str, Any] = {
        "output_state": "posted" if new else "nothing_new",
        "dry_run": dry_run,
        "changed": bool(new) or remembered != reported,
        "problems": [problem.text for problem in problems],
        "new_problems": [problem.text for problem in new],
    }
    if dry_run:
        told = [f"tell {RECIPIENT} of {len(new)} new problem(s)"] if new else []
        output["planned_actions"] = [*told, f"update {check.paths.reported_file}"] if output["changed"] else []
        return output
    if new:
        text = f"The daily check of the maintenance jobs found {len(new)} new problem(s) (maintenance_manager__runbook, section 7):\n" + "".join(
            f"- {problem.text}\n" for problem in new
        )
        outcome = run_send_named_agent_message(SENDER, RECIPIENT, text, check.run)
        if outcome.reached:
            remembered |= {problem.key: check.now.isoformat() for problem in new}
        else:
            reason = f"couldn't tell {RECIPIENT} ({outcome.problem}); the next run tries again"
            output |= {"output_state": "error", "reasons": [reason]}
    if output["changed"]:
        write_file_atomically(check.paths.reported_file, json.dumps(remembered, indent=1) + "\n", 0o600)
    return output


def run_maintenance_jobs_check_cli(
    argv: Sequence[str] | None = None, *, paths: CheckPaths | None = None, now: datetime | None = None, run: Runner = subprocess.run
) -> int:
    parser = ToolArgumentParser(
        tool_name=TOOL_NAME,
        prog=PROGRAM,
        description=(
            f"Look on ned-box for maintenance jobs that have silently stopped, and tell {RECIPIENT} each problem once, and again after "
            f"{REPORTED_KEEP.days} days if it is still there. Exit 0 if there is no new problem, 1 if there was one and it was told, 2 if it couldn't be told."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="only print the problems: send nothing and remember nothing")
    args = parser.parse_args(argv)
    try:
        output = run_maintenance_jobs_check(Check(paths or CheckPaths(), run, now or datetime.now(UTC)), args.dry_run)
    except Exception as error:  # noqa: BLE001
        output = {"output_state": "error", "reasons": [f"{type(error).__name__}: {error}"]}
    return print_tool_output(TOOL_NAME, output, EXIT_CODES)


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {PROGRAM}", file=sys.stderr)
    sys.exit(2)
