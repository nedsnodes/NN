"""Run NN's outside_dependency_tests once and record the result: the job ned-box's hourly systemd user timer runs, with --if_due.

Usage (the timer adds --if_due; by hand, leave it out):
    uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.outside_dependency_tests_run [--if_due | --dry-run | --no_record]

outside_dependency_tests (*__outside_dependency_test.py; test_systems__HLD, section 3) check that the outside programs and APIs NN relies on
still behave as NN's code expects. Plain uv run pytest skips them; this job finds every one under
src/nn, runs them with pytest and reads pytest's JUnit report. A check that raises OutsideDependencyStepMalfunctioned couldn't reach a verdict; any
other failure is a verdict. A check that needn't run each time skips with a reason that starts with "not due: ", which counts as not_due
and changes no verdict; any other skip counts as a failure.

Every run appends a results line to ~/.local/state/nn-tests/outside_dependency_tests.jsonl. On fail, step_malfunctioned or error it also
writes an alert file to ~/.local/state/nn-tests/alerts/ and sends TEST_ALERT_RECIPIENT one message.

Output is one JSON object on stdout. output_state: "pass" (every check passed or wasn't due), "fail" (a check failed),
"step_malfunctioned" (no check failed, but some couldn't reach a verdict), "error" (pytest couldn't run or collect the
outside_dependency_tests, or its report was unreadable). Exit 0 for pass, 1 for fail, 2 for step_malfunctioned and error.

--if_due runs the tests only when find_due_reason says that they are due; otherwise output_state is "not_due", with exit 0, and
nothing is recorded.
--dry-run runs and writes nothing: it lists the planned actions, with output_state "planned" and exit 0,
or "error" if there is no outside_dependency_test to run. --no_record runs
the outside_dependency_tests and reports the verdict, but records no result and sends no alert. The tests themselves
still write to their test doc and their sentinel file.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

from nn import log_unusual_event
from nn.common.command_frame__common import ToolArgumentParser, print_tool_output
from nn.test_systems.test_run_record__common import (
    TEST_ALERT_RECIPIENT,
    record_test_result,
    recorded_results_file,
)

OUTSIDE_DEPENDENCY_TOOL_NAME = "outside_dependency_tests_run"
OUTSIDE_DEPENDENCY_SUITE = "outside_dependency_tests"
OUTSIDE_DEPENDENCY_SENDER = "outside-dependency-tests-run"
OUTSIDE_DEPENDENCY_EXIT_CODES = {"pass": 0, "planned": 0, "not_due": 0, "fail": 1}
OUTSIDE_DEPENDENCY_PYTEST_TIMEOUT_S = 20 * 60
OUTSIDE_DEPENDENCY_STEP_MALFUNCTIONED_EXCEPTION = "OutsideDependencyStepMalfunctioned"
OUTSIDE_DEPENDENCY_LASTING_OUTAGE = timedelta(hours=12)
# An hour over 7 days, because a paid check inside the run skips itself for 7 days after its own pass, which comes later than the run's start.
OUTSIDE_DEPENDENCY_WAIT_AFTER_PASS = timedelta(days=7, hours=1)
OUTSIDE_DEPENDENCY_WAIT_AFTER_OTHER = timedelta(days=1)  # so that a failure that lasts is reported each day
OUTSIDE_DEPENDENCY_PROGRAMS = ("claude", "codex", "agy", "gh")  # each is updated without NN's doing, so a new version makes the tests due
OUTSIDE_DEPENDENCY_NOT_DUE_PREFIX = "not due: "
OUTSIDE_DEPENDENCY_FOLDER = Path(__file__).resolve().parents[3]  # src/nn
OUTSIDE_DEPENDENCY_TEST_PATTERN = "*__outside_dependency_test.py"

Runner = Callable[..., subprocess.CompletedProcess]


@dataclass(frozen=True)
class OutsideDependencyPaths:
    outside_dependency_folder: Path = OUTSIDE_DEPENDENCY_FOLDER
    results_folder: Path = field(default_factory=lambda: Path.home() / ".local" / "state" / "nn-tests")

    def outside_dependency_test_files(self) -> list[Path]:
        """Every check file in the folder and below it, in a stable order. Installed packages in a .venv aren't NN's."""
        found = self.outside_dependency_folder.rglob(OUTSIDE_DEPENDENCY_TEST_PATTERN)
        files = sorted(path for path in found if ".venv" not in path.relative_to(self.outside_dependency_folder).parts)
        if not files:
            raise OutsideDependencyRunError(f"no {OUTSIDE_DEPENDENCY_TEST_PATTERN} file in {self.outside_dependency_folder} or below it")
        return files


class OutsideDependencyRunError(Exception):
    """pytest couldn't run or collect the outside_dependency_tests, or its report was unreadable."""


def build_outside_dependency_pytest_command(python: str, files: Sequence[Path], junit: Path) -> list[str]:
    # The project's addopts ignore *__outside_dependency_test.py; replace them. Files named on the command line are
    # collected whatever python_files says.
    return [python, "-m", "pytest", "-o", "addopts=--import-mode=importlib", "-p", "no:cacheprovider", "-q", f"--junitxml={junit}", *map(str, files)]


def read_outside_dependency_junit(junit: Path) -> dict[str, dict]:
    """Each test's outcome ("pass", "fail", "step_malfunctioned" or "not_due") and reason, keyed by file::test."""
    try:
        root = ElementTree.parse(junit).getroot()
    except (OSError, ElementTree.ParseError) as error:
        raise OutsideDependencyRunError(f"can't read pytest's report {junit}: {error}") from error
    checks: dict[str, dict] = {}
    for case in root.iter("testcase"):
        name = f"{case.get('classname', '').rsplit('.', 1)[-1]}::{case.get('name', '')}"
        problem = next((child for child in case if child.tag in ("failure", "error", "skipped")), None)
        if problem is None:
            checks[name] = {"outcome": "pass"}
            continue
        message = " ".join((problem.get("message") or problem.text or problem.tag).split())[:400]
        raised = message.split(":", 1)[0]  # pytest's message starts with the exception's qualified name
        outcome = "step_malfunctioned" if problem.tag != "skipped" and raised.rsplit(".", 1)[-1] == OUTSIDE_DEPENDENCY_STEP_MALFUNCTIONED_EXCEPTION else "fail"
        if problem.tag == "skipped" and message.startswith(OUTSIDE_DEPENDENCY_NOT_DUE_PREFIX):
            outcome = "not_due"
        checks[name] = {"outcome": outcome, "reason": message if problem.tag != "skipped" else f"skipped: {message}"}
    return checks


def run_outside_dependency_tests(paths: OutsideDependencyPaths, run: Runner, python: str) -> dict:
    files = paths.outside_dependency_test_files()
    with tempfile.TemporaryDirectory(prefix="nn-outside-dependency-tests-") as folder:
        junit = Path(folder) / "junit.xml"
        try:
            completed = run(
                build_outside_dependency_pytest_command(python, files, junit),
                cwd=paths.outside_dependency_folder,
                capture_output=True,
                text=True,
                timeout=OUTSIDE_DEPENDENCY_PYTEST_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise OutsideDependencyRunError(f"pytest failed to run: {type(error).__name__}: {error}") from error
        if completed.returncode not in (0, 1):  # 2 interrupted (a collection error), 3 internal, 4 usage, 5 nothing collected
            tail = (completed.stdout + completed.stderr).strip()[-400:]
            raise OutsideDependencyRunError(f"pytest exited {completed.returncode} without a verdict: {tail}")
        checks = read_outside_dependency_junit(junit)
    if not checks:
        raise OutsideDependencyRunError("pytest's report lists no outside_dependency_test checks")
    outcomes = {check["outcome"] for check in checks.values()}
    state = "fail" if "fail" in outcomes else "step_malfunctioned" if "step_malfunctioned" in outcomes else "pass"
    reasons = [f"{name}: {check['reason']}" for name, check in checks.items() if check["outcome"] not in ("pass", "not_due")]
    return {"output_state": state, "checks": {name: check["outcome"] for name, check in checks.items()}, "reasons": reasons}


def read_program_versions(run: Runner) -> dict[str, str]:
    """What each program prints for --version, or "" if it can't say: the tests themselves then find out why."""
    versions = {}
    for program in OUTSIDE_DEPENDENCY_PROGRAMS:
        try:
            completed = run([program, "--version"], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            versions[program] = ""
            continue
        versions[program] = completed.stdout.strip().partition("\n")[0] if completed.returncode == 0 else ""
    return versions


def find_due_reason(results: Path, versions: dict[str, str], now: datetime) -> str:
    """Why the tests should run now, or "" if they shouldn't. Results that can't be read are a reason, because a run is cheap."""
    try:
        last = json.loads(results.read_text(encoding="utf-8").splitlines()[-1])
        started_at, passed, before = datetime.fromisoformat(last["started_at"]), last["output_state"] == "pass", last["versions"]
    except (OSError, ValueError, LookupError, TypeError) as error:
        return f"the last run can't be read from {results} ({type(error).__name__})"
    # A program that can't say its version for a moment, as while it is being updated, isn't a new version.
    changed = [f"{program} is now {version}" for program, version in versions.items() if version and version != before.get(program)]
    if changed:
        return ", ".join(changed)
    wait = OUTSIDE_DEPENDENCY_WAIT_AFTER_PASS if passed else OUTSIDE_DEPENDENCY_WAIT_AFTER_OTHER
    if now - started_at >= wait:
        return f"the last run was {wait.days} or more days ago" if passed else "the last run didn't pass, and was a day or more ago"
    return ""


def has_malfunctioned_for_12_hours(results: Path, started_at: str) -> bool:
    """Whether every recorded run back to one that started at least 12 hours before started_at ended as step_malfunctioned.

    A second run by hand during the same short outage isn't enough.
    """
    try:
        lines = results.read_text(encoding="utf-8").splitlines()
        for line in reversed(lines):
            earlier = json.loads(line)
            if earlier["output_state"] != "step_malfunctioned":
                return False
            if datetime.fromisoformat(started_at) - datetime.fromisoformat(earlier["started_at"]) >= OUTSIDE_DEPENDENCY_LASTING_OUTAGE:
                return True
    except FileNotFoundError:
        return False
    except (OSError, ValueError, LookupError, TypeError) as error:  # it must not keep the result and the alert from going out
        log_unusual_event(
            "dab1b1500b11a391a77d4b8756c16917", "file_unusable", "The earlier runs can't be read, so the alert takes the outage for a short one", error
        )
    return False


def record_outside_dependency_result(output: dict, paths: OutsideDependencyPaths, run: Runner) -> None:
    rerun = f"To run it again by hand, on ned-box:\nuv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}"
    if has_malfunctioned_for_12_hours(recorded_results_file(paths.results_folder, OUTSIDE_DEPENDENCY_SUITE), output["started_at"]):
        next_run = "It has ended this way for at least 12 hours: act now, and find the cause. Don't wait for the timer's next run, which comes within a day."
    else:
        next_run = "The timer runs it again within a day: act only if that run ends the same way."
    record_test_result(
        output,
        paths.results_folder,
        OUTSIDE_DEPENDENCY_SUITE,
        subject=OUTSIDE_DEPENDENCY_SUITE,
        details=rerun,
        next_run=next_run,
        sender=OUTSIDE_DEPENDENCY_SENDER,
        run=run,
    )


def build_outside_dependency_tests_run_parser() -> argparse.ArgumentParser:
    parser = ToolArgumentParser(
        tool_name=OUTSIDE_DEPENDENCY_TOOL_NAME,
        prog=f"uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}",
        description=(
            "Exit 0 if every outside_dependency_test check passed or none was due, 1 if one failed, 2 if it couldn't reach a verdict (with --dry-run: 0, or 2 if there is none to run). Runs NN's outside_dependency_tests "
            f"(the outside programs and APIs NN relies on) and alerts {TEST_ALERT_RECIPIENT} on failure."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list the planned actions; run nothing, write nothing")
    mode.add_argument(
        "--if_due", action="store_true", help="run them only after a new version of a program, a week after a pass, or a day after any other result"
    )
    mode.add_argument("--no_record", action="store_true", help="run the outside_dependency_tests and report; record no result, send no alert")
    return parser


def main(
    arguments: Sequence[str],
    paths: OutsideDependencyPaths | None = None,
    run: Runner = subprocess.run,
    python: str = sys.executable,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
) -> int:
    paths = paths or OutsideDependencyPaths()
    started_at = now()
    args = build_outside_dependency_tests_run_parser().parse_args(arguments)
    output: dict = {
        "suite": OUTSIDE_DEPENDENCY_SUITE,
        "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "dry_run": args.dry_run,
        "no_record": args.no_record,
        "changed": True,
        "warnings": [],
    }
    results_file = recorded_results_file(paths.results_folder, OUTSIDE_DEPENDENCY_SUITE)
    if args.dry_run:
        try:
            files = [str(path.relative_to(paths.outside_dependency_folder)) for path in paths.outside_dependency_test_files()]
        except OutsideDependencyRunError as error:
            output.update({"output_state": "error", "reasons": [str(error)]})
            return print_tool_output(OUTSIDE_DEPENDENCY_TOOL_NAME, output, OUTSIDE_DEPENDENCY_EXIT_CODES)
        output["output_state"] = "planned"
        output["planned_actions"] = [
            f"run {', '.join(files)} in {paths.outside_dependency_folder}, some of which write to their test doc and sentinel file",
            f"append a results line to {results_file}",
            f"unless every check passes, write an alert file and send {TEST_ALERT_RECIPIENT} one message",
        ]
        return print_tool_output(OUTSIDE_DEPENDENCY_TOOL_NAME, output, OUTSIDE_DEPENDENCY_EXIT_CODES)
    try:
        output["versions"] = read_program_versions(run)
        if args.if_due:
            reason = find_due_reason(results_file, output["versions"], started_at)
            if not reason:
                output.update({"output_state": "not_due", "changed": False})
                return print_tool_output(OUTSIDE_DEPENDENCY_TOOL_NAME, output, OUTSIDE_DEPENDENCY_EXIT_CODES)
            output["due_reason"] = reason
        output.update(run_outside_dependency_tests(paths, run, python))
    except OutsideDependencyRunError as error:
        output.update({"output_state": "error", "reasons": [str(error)]})
    except Exception as error:  # noqa: BLE001 - the required top-level catch
        output.update({"output_state": "error", "reasons": [f"unexpected {type(error).__name__}: {error}"]})
    if not args.no_record:
        try:
            record_outside_dependency_result(output, paths, run)
        except Exception as error:  # noqa: BLE001 - recording must never hide the verdict already reached
            output["warnings"].append(f"couldn't record the result under {paths.results_folder}: {error}")
    return print_tool_output(OUTSIDE_DEPENDENCY_TOOL_NAME, output, OUTSIDE_DEPENDENCY_EXIT_CODES)


if __name__ == "__main__":
    sys.stderr.write(
        f"{OUTSIDE_DEPENDENCY_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}\n"
    )
    sys.exit(2)
