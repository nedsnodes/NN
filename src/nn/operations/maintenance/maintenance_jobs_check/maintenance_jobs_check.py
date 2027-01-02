"""Once a day, look for maintenance jobs that have silently stopped, and tell maintenance_manager only what is wrong.

The failure alert of a job can't see a timer that has stopped, a log that nobody writes any more, or an alert that wasn't delivered.
The check also tells whoever judges repeated code when a round of that is due, because no timer starts one. And it looks at Ubuntu's
own updates, which aren't a job of NN's: whether they still run, and whether they have long waited for a restart.
"""

from __future__ import annotations

import json
import plistlib
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from nn.agent_systems.named_agents.named_agent_park import NN_LEADER
from nn.agent_systems.named_agents.named_agent_session_dialog import PACIFIC
from nn.agent_systems.named_agents.send_named_agent_message import run_send_named_agent_message
from nn.common.atomic_file_write__common import write_file_atomically
from nn.common.command_frame__common import ToolArgumentParser, run_and_print_tool_output
from nn.common.command_run__common import Runner, run_command
from nn.operations.maintenance.agent_temp_files_delete.agent_temp_files_delete import find_newest_snapshot_start
from nn.operations.maintenance.failed_calls_digest.failed_calls_digest_pace__common import COUNT_WAIT, SIGNS_WAIT, DigestPace, DigestPaths
from nn.operations.maintenance.mac_files_push.pages_fetch import PAGES_FOLDERS
from nn.operations.maintenance.maintenance_jobs_check.job_records import (
    LogLine,
    read_last_btrbk_success,
    read_last_record,
    read_last_run_time,
    read_last_saved_moment,
    read_mac_status,
    read_save_errors,
    read_time,
    read_unconfirmed_alerts,
)
from nn.operations.maintenance.maintenance_jobs_check.system_updates import read_kernel_needs_restart, read_pending_restart
from nn.operations.maintenance.repeated_code_find.project__common import NN, Project, list_projects
from nn.operations.maintenance.repeated_code_find.repeated_code_find import find_due_round
from nn.operations.maintenance.reported_items__common import read_reported_items

TOOL_NAME = "maintenance_jobs_check"
PROGRAM = f"uv run --project ~/NN python -m nn.operations.maintenance.{TOOL_NAME}"
SENDER = "maintenance-jobs-check"
RECIPIENT = "maintenance_manager"
TESTS_RECIPIENT = "test_systems_manager"  # judges repeated code in tests
REPORTED_KEEP = timedelta(days=7)  # a problem that is still there is told again after this
LATE_TIMER = timedelta(hours=1)
LATE_DIGEST = timedelta(hours=3)  # it looks every hour whether a search is due
UNTESTED_LIMIT = timedelta(hours=6)  # nn-all-tests waits at most 3 hours after its last run
RESTART_WAIT = timedelta(days=7)  # Livepatch mends the running kernel meanwhile
UPDATES_LIMIT = timedelta(days=3)  # they run daily
COMMAND_TIMEOUT_S = 60
ASK_FOR_RESTART = "Please agree on a time with operations_manager, who restarts ned-box as ned_box_restart__runbook says."
EXIT_CODES = {"nothing_new": 0, "posted": 1}


@dataclass(frozen=True)
class CheckPaths:
    home: Path = field(default_factory=Path.home)
    btrbk_log: Path = Path("/var/log/btrbk.log")
    timeshift_logs: Path = Path("/var/log/timeshift")
    apt_stamps: Path = Path("/var/lib/apt/periodic")
    restart_mark: Path = Path("/run/reboot-required")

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
    def mac_status(self) -> Path:
        return self.agents / "mac-state/mac-status.txt"

    @property
    def mac_push_log(self) -> Path:
        return self.mac_logs / "mac-transcripts-push.log"

    @property
    def mac_fetch_log(self) -> Path:
        return self.mac_logs / "ned-box-records-fetch.log"

    @property
    def mac_cloud_copy_log(self) -> Path:
        return self.mac_logs / "records-cloud-copy.log"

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
    recipient: str = RECIPIENT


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
            self.find_late_digest,
            self.find_untested_main,
            self.find_unconfirmed_alerts,
            self.find_save_errors,
            self.find_failed_mac_jobs,
            self.find_old_mac_checkout,
            self.find_stale_worktrees,
            self.find_due_rounds,
            self.find_failed_updates,
            self.find_old_update_stamps,
            self.find_pending_restart,
            self.find_kernel_restart,
        ):
            try:
                yield from part()
            except Exception as error:  # noqa: BLE001
                name = part.__name__.removeprefix("find_").replace("_", " ")
                yield Problem(f"part {name}", f"The part of this check that looks for {name} couldn't be done ({type(error).__name__}: {error}).")

    def find_stopped_timers(self) -> Iterator[Problem]:
        listed = {timer["unit"]: timer for timer in json.loads(self._run("systemctl", "--user", "list-timers", "--all", "--output=json").stdout)}
        for name in sorted(file.name for file in self._list_unit_files("*.timer")):
            due = (listed.get(name) or {}).get("next")
            if not due and self._run("systemctl", "--user", "show", name, "--property=SubState", "--value").stdout.strip() == "running":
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
        # One missed run of a daily job must show on the same day, so its limit is below 24 hours plus the time from its run to this check's.
        records: list[tuple[str, Callable[[], datetime | None], int]] = [
            ("the last run of the transcript sweep (transcript-sweep.jsonl)", lambda: read_last_run_time(paths.state / "transcript-sweep.jsonl"), 3),
            ("the last state that session_state_save_hook saved (moments.jsonl)", lambda: read_last_saved_moment(paths.agents / "agent_temp_files_kept"), 24),
            (f"the last hourly snapshot that succeeded ({paths.btrbk_log})", lambda: read_last_btrbk_success(paths.btrbk_log), 2),
            (f"the start of Timeshift's newest finished snapshot ({paths.timeshift_logs})", lambda: find_newest_snapshot_start(paths.timeshift_logs), 12),
            ("the Mac's status file (mac-status.txt)", lambda: read_mac_status(paths.mac_status).at, 24),
            ("the Mac's last good push of its files (mac-transcripts-push.log)", lambda: read_last_run_time(paths.mac_push_log, "pushed"), 24),
            ("the Mac's last good fetch of ned-box's records (ned-box-records-fetch.log)", lambda: read_last_run_time(paths.mac_fetch_log, "fetched"), 24),
            ("the Mac's last good cloud copy (records-cloud-copy.log)", lambda: read_last_run_time(paths.mac_cloud_copy_log, "uploaded"), 24),
            *(
                (f"the Mac's last good fetch of {name} (mac-status.txt)", lambda name=name: read_mac_status(paths.mac_status).pages_fetched.get(name), 24)
                for name in PAGES_FOLDERS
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

    def find_late_digest(self) -> Iterator[Problem]:
        paths = DigestPaths(self.paths.home)
        pace = DigestPace(paths)
        for name, what, last, wait in (
            ("failed-calls digest", "count of the failed calls", pace.find_last_count(), COUNT_WAIT),
            ("search for signs", "search for signs of recurring problems", pace.find_last_signs_search(), SIGNS_WAIT),
        ):
            if last is None or self.now - last > wait + LATE_DIGEST:
                when = f"was at {last.isoformat(timespec='minutes')}" if last else "wasn't found"
                often = "every 7 days" if wait == COUNT_WAIT else "once a day"
                yield Problem(name, f"The digest's last {what} {when} ({paths.runs_log}). It should come {often}.")
                if pace.find_last_count() is None:
                    return  # without a log, both are missing, for one reason

    def find_untested_main(self) -> Iterator[Problem]:
        last = read_last_record(self.paths.home / ".local/state/NN_logs/test_systems/all_tests.jsonl")
        if last is None:
            yield Problem("all tests", "No run of all tests was found (all_tests.jsonl). Tell test_systems_manager.")
            return
        untested = self._run("git", "-C", str(self.paths.repo), "log", "--format=%cI", f"{last['main_sha']}..origin/main").stdout.split()
        if untested and self.now - min(map(read_time, untested)) > UNTESTED_LIMIT:
            text = f"Main has {len(untested)} commits since the last run of all tests ({last['started_at']}), and the oldest is from {min(untested, key=read_time)}."
            yield Problem("all tests", f"{text} Tell test_systems_manager.")

    def find_unconfirmed_alerts(self) -> Iterator[Problem]:
        """One problem for each job: a job that runs every two minutes writes dozens of these lines while no message can be sent."""
        by_job: dict[str, list[LogLine]] = {}
        for line in read_unconfirmed_alerts(self.paths.state / "job-failures.log"):
            if self._is_recent(line):
                by_job.setdefault(line.text.split()[2], []).append(line)
        for job, lines in by_job.items():
            count = f"{len(lines)} alerts about {job} may have" if len(lines) > 1 else f"An alert about {job} may have"
            text = "reached nobody. See whether its cause was dealt with, and if not, treat it as if it had arrived"
            last = "The last one: " if len(lines) > 1 else ""
            yield Problem(f"not told {lines[-1].text[:80]}", f"{count} {text}. {last}{lines[-1].text[:300]}")

    def find_save_errors(self) -> Iterator[Problem]:
        log = self.paths.state / "session_state_save_errors.log"
        if recent := [line.text for line in read_save_errors(log) if self._is_recent(line)]:
            text = f"{log} has {len(recent)} errors of the last {REPORTED_KEEP.days} days. The last one: {recent[-1][:300]}"
            yield Problem(f"save errors {recent[-1][:80]}", text)

    def find_failed_mac_jobs(self) -> Iterator[Problem]:
        status = read_mac_status(self.paths.mac_status)
        if status.unknown:
            yield Problem("mac launchd", f"The Mac couldn't say how its jobs ran: {status.unknown[:300]}")
        elif status.at:
            for file in sorted((self.paths.repo / "src/nn").rglob("nn-*.plist")):
                job = plistlib.loads(file.read_bytes())["Label"]
                if job not in status.loaded_jobs:
                    text = f"The Mac's job {job} isn't loaded, so it doesn't run. Ask nn-leader, who works on the Mac, to load it again: {file.name} says how."
                    yield Problem(f"mac job not loaded {job}", text)
        for job, code in status.failed_jobs.items():
            log = f"Read its log in {self.paths.mac_logs}, or if it isn't copied there, ask nn-leader, who works on the Mac, to read it."
            yield Problem(f"mac job {job}", f"The last run of the Mac's job {job} ended with exit code {code}. {log}")

    def find_old_mac_checkout(self) -> Iterator[Problem]:
        last = read_last_record(self.paths.mac_push_log)
        if last and last.get("nn_update") == "failed":
            reasons = "; ".join(last.get("reasons") or ["it gave no reason"])
            yield Problem("mac NN update", f"The Mac's ~/NN isn't updated any more: {reasons[:300]}")

    def find_stale_worktrees(self) -> Iterator[Problem]:
        listed = self._run("git", "-C", str(self.paths.repo), "worktree", "prune", "--dry-run", "-v").stderr
        if stale := [line for line in listed.splitlines() if line.startswith("Removing ")]:
            text = f"Git still lists {len(stale)} worktrees whose folder is gone. Run git -C ~/NN worktree prune. The first: {stale[0][:200]}"
            yield Problem("stale worktrees", text)

    def find_due_rounds(self) -> Iterator[Problem]:
        for project in list_projects(self.paths.home).values():
            try:
                yield from self._find_due_rounds_of(project)
            except Exception as error:  # noqa: BLE001 - such as a checkout that is gone, which must not hide the rounds of the others
                text = f"Repeated code of {project.name} couldn't be searched for ({type(error).__name__}: {error})."
                yield Problem(f"rounds of {project.name}", text, project.judge or RECIPIENT)

    def _find_due_rounds_of(self, project: Project) -> Iterator[Problem]:
        for tests, nn_judge in ((False, RECIPIENT), (True, TESTS_RECIPIENT)):
            if due := find_due_round(project, self.now, tests=tests):
                last = f"the last round was on {due.last_round_at.astimezone(PACIFIC):%Y-%m-%d}" if due.last_round_at else "there was no round yet"
                what = ("tests" if tests else "code") + ("" if project.name == NN else f" of {project.name}")
                text = (
                    f"A round of the search for repeated {what} is due: {due.due_repeats} repeats are new, or changed since they were judged, and {last}. "
                    f"List them, judge them, and record all verdicts in one call (maintenance__contract, section 27):\n"
                    f"    {due.list_command}\n    {due.record_command}"
                )
                # The time makes the next round a new problem, also if no run of this check falls between the two.
                yield Problem(f"round {what} after {due.last_round_at}", text, project.judge or nn_judge)

    def find_failed_updates(self) -> Iterator[Problem]:
        result = self._run("systemctl", "show", "apt-daily-upgrade.service", "--property=Result", "--value").stdout.strip()
        if result != "success":
            yield Problem("updates failed", f"The last run of ned-box's system updates failed ({result}). Read journalctl -u apt-daily-upgrade.service.")

    def find_old_update_stamps(self) -> Iterator[Problem]:
        # upgrade-stamp and not unattended-upgrades-stamp, which is also written after a run in which a package failed.
        for stamp, what in (("update-success-stamp", "fetched the lists of updates"), ("upgrade-stamp", "installed its system updates")):
            file = self.paths.apt_stamps / stamp
            at = datetime.fromtimestamp(file.stat().st_mtime, UTC) if file.is_file() else None
            if at is None or self.now - at > UPDATES_LIMIT:
                when = f"at {at.isoformat(timespec='minutes')}" if at else "at an unknown time"
                text = f"ned-box last {what} without an error {when} ({file}). It should do so daily. Read /var/log/unattended-upgrades and journalctl -u 'apt-daily*'."
                yield Problem(f"updates {stamp}", text)

    def find_pending_restart(self) -> Iterator[Problem]:
        pending = read_pending_restart(self.paths.restart_mark, self._run)
        if pending and self.now - pending.since > RESTART_WAIT:
            packages = f" Packages that need it: {', '.join(pending.packages)[:300]}." if pending.packages else ""
            text = f"ned-box has needed a restart since {pending.since.astimezone(PACIFIC):%Y-%m-%d} to finish its system updates.{packages}"
            yield Problem("restart pending", f"{text} {ASK_FOR_RESTART}", NN_LEADER)

    def find_kernel_restart(self) -> Iterator[Problem]:
        if read_kernel_needs_restart(self.run):
            text = "Livepatch says that ned-box needs a restart, because it can't mend the running kernel any more without one."
            yield Problem("kernel restart", f"{text} {ASK_FOR_RESTART}", NN_LEADER)

    def _is_recent(self, line: LogLine) -> bool:
        """Whether to tell a line. As long as a told problem is remembered, so that it is told once, and again only after a message that failed."""
        return self.now - line.at < REPORTED_KEEP

    def _list_unit_files(self, *patterns: str) -> list[Path]:
        return sorted(file for pattern in patterns for file in (self.paths.repo / "src/nn").rglob(pattern) if file.name.startswith(("nn-", "NN_job")))

    def _run(self, *command: str) -> subprocess.CompletedProcess:
        return run_command(command, self.run, timeout=COMMAND_TIMEOUT_S, error=RuntimeError)


def group_by_recipient(problems: list[Problem]) -> dict[str, list[Problem]]:
    groups: dict[str, list[Problem]] = {}
    for problem in problems:
        groups.setdefault(problem.recipient, []).append(problem)
    return groups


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
        told = [f"tell {recipient} of {len(theirs)} new problem(s)" for recipient, theirs in group_by_recipient(new).items()]
        output["planned_actions"] = [*told, f"update {check.paths.reported_file}"] if output["changed"] else []
        return output
    reasons = []
    for recipient, theirs in group_by_recipient(new).items():
        page = " (maintenance_manager__runbook, section 7)" if recipient == RECIPIENT else ""
        text = f"The daily check of the maintenance jobs has {len(theirs)} new point(s) for you{page}:\n" + "".join(f"- {problem.text}\n" for problem in theirs)
        outcome = run_send_named_agent_message(SENDER, recipient, text, check.run, can_wait=recipient == NN_LEADER)  # a program reaches it only so
        if outcome.reached:
            remembered |= {problem.key: check.now.isoformat() for problem in theirs}
        else:
            reasons.append(f"couldn't tell {recipient} ({outcome.problem}); the next run tries again")
    if reasons:
        output |= {"output_state": "error", "reasons": reasons}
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
            f"Look on ned-box for maintenance jobs and system updates that have silently stopped, and tell {RECIPIENT} each problem once, and again after "
            f"{REPORTED_KEEP.days} days if it is still there. Also tell {RECIPIENT}, or {TESTS_RECIPIENT} for tests, when a round of "
            f"repeated_code_find is due for NN, and another project's judge when one is due there or couldn't be done, and {NN_LEADER} when ned-box has long needed a restart. Exit 0 if there is no new problem, 1 if there was one and it was told, 2 if it couldn't be told."
        ),
    )
    parser.add_argument("--dry-run", action="store_true", help="only print the problems: send nothing and remember nothing")
    args = parser.parse_args(argv)
    return run_and_print_tool_output(
        TOOL_NAME, lambda: run_maintenance_jobs_check(Check(paths or CheckPaths(), run, now or datetime.now(UTC)), args.dry_run), EXIT_CODES
    )


if __name__ == "__main__":
    print(f"{TOOL_NAME}: Run the package instead: {PROGRAM}", file=sys.stderr)
    sys.exit(2)
