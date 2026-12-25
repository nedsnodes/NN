"""Run NN's outside_dependency_tests once and record the result: the job ned-box's daily systemd user timer runs.

Usage (the timer runs it daily; run it by hand the same way):
    uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.outside_dependency_tests_run [--dry-run | --no_record]

outside_dependency_tests (*__outside_dependency_test.py, NN Test Systems__hld §5) check that the outside programs and APIs NN relies on
still behave as NN's code expects. Plain uv run pytest skips them; this job finds every one under
src/nn, runs them with pytest and reads pytest's JUnit report. A check that raises OutsideDependencyNoAnswer couldn't reach a verdict; any
other failure is a verdict. A check that needn't run every day skips with a reason that starts with "not due: ", which counts as not_due
and changes no verdict; any other skip counts as a failure.

Every run appends a results line to ~/.local/state/nn-tests/outside_dependency_tests.jsonl. On fail, no_answer or error it also
writes an alert file to ~/.local/state/nn-tests/alerts/ and sends TEST_ALERT_RECIPIENT one message.

Output is one JSON object on stdout. output_state: "pass" (every check passed or wasn't due), "fail" (a check failed),
"no_answer" (no check failed, but some couldn't reach a verdict), "error" (pytest couldn't run or collect the
outside_dependency_tests, or its report was unreadable). Exit 0 for pass, 1 for fail, 2 for no_answer and error.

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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from nn.test_systems.test_run_record__common import (
    TEST_ALERT_KINDS,
    TEST_ALERT_RECIPIENT,
    recorded_last_run_stamp,
    recorded_results_file,
    send_test_alert,
    write_test_result,
)

OUTSIDE_DEPENDENCY_TOOL_NAME = "outside_dependency_tests_run"
OUTSIDE_DEPENDENCY_SUITE = "outside_dependency_tests"
OUTSIDE_DEPENDENCY_SENDER = "outside-dependency-tests-run"
OUTSIDE_DEPENDENCY_EXIT_CODES = {"pass": 0, "planned": 0, "fail": 1}
OUTSIDE_DEPENDENCY_PYTEST_TIMEOUT_S = 20 * 60
OUTSIDE_DEPENDENCY_NO_ANSWER_EXCEPTION = "OutsideDependencyNoAnswer"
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
    """Each test's outcome ("pass", "fail", "no_answer" or "not_due") and reason, keyed by file::test."""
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
        outcome = "no_answer" if problem.tag != "skipped" and raised.rsplit(".", 1)[-1] == OUTSIDE_DEPENDENCY_NO_ANSWER_EXCEPTION else "fail"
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
    # pytest exits 0 when checks were skipped and none failed; a skipped check counts as fail here.
    unskipped = {check["outcome"] for check in checks.values() if not check.get("reason", "").startswith("skipped: ")}
    if completed.returncode == 0 and unskipped - {"pass"}:
        raise OutsideDependencyRunError(f"pytest exited 0 but its report shows {sorted(outcomes)}")
    if completed.returncode == 1 and outcomes <= {"pass", "not_due"}:
        raise OutsideDependencyRunError("pytest exited 1 but its report shows every check passed")
    state = "fail" if "fail" in outcomes else "no_answer" if "no_answer" in outcomes else "pass"
    reasons = [f"{name}: {check['reason']}" for name, check in checks.items() if check["outcome"] not in ("pass", "not_due")]
    return {"output_state": state, "checks": {name: check["outcome"] for name, check in checks.items()}, "reasons": reasons}


def record_outside_dependency_result(output: dict, paths: OutsideDependencyPaths, run: Runner) -> None:
    alert = write_test_result(output, paths.results_folder, OUTSIDE_DEPENDENCY_SUITE)
    if alert is None:
        return
    body = (
        f"outside_dependency_tests {TEST_ALERT_KINDS[output['output_state']]}: {'; '.join(output['reasons'])}. "
        f"Results: {recorded_results_file(paths.results_folder, OUTSIDE_DEPENDENCY_SUITE)}. Alert file: {alert}. "
        f"Rerun by hand on ned-box: uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}"
    )
    warning = send_test_alert(body, alert, sender=OUTSIDE_DEPENDENCY_SENDER, run=run)
    if warning:
        output["warnings"].append(warning)


def build_outside_dependency_tests_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}",
        allow_abbrev=False,
        description=(
            "Exit 0 if every outside_dependency_test check passed or wasn't due, 1 if one failed, 2 if it couldn't reach a verdict (with --dry-run: 0, or 2 if there is none to run). Runs NN's outside_dependency_tests "
            f"(the outside programs and APIs NN relies on) and alerts {TEST_ALERT_RECIPIENT} on failure."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list the planned actions; run nothing, write nothing")
    mode.add_argument("--no_record", action="store_true", help="run the outside_dependency_tests and report; record no result, send no alert")
    return parser


def print_outside_dependency_output(output: dict, summary: str | None = None) -> int:
    if summary is not None:
        print(f"{OUTSIDE_DEPENDENCY_TOOL_NAME}: {' '.join(summary.split())}", file=sys.stderr)
    json.dump(output, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return OUTSIDE_DEPENDENCY_EXIT_CODES.get(output["output_state"], 2)


def main(arguments: Sequence[str], paths: OutsideDependencyPaths | None = None, run: Runner = subprocess.run, python: str = sys.executable) -> int:
    paths = paths or OutsideDependencyPaths()
    args = build_outside_dependency_tests_run_parser().parse_args(arguments)
    output: dict = {
        "suite": OUTSIDE_DEPENDENCY_SUITE,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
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
            return print_outside_dependency_output(output, f"error: {error}")
        output["output_state"] = "planned"
        output["planned_actions"] = [
            f"run {', '.join(files)} in {paths.outside_dependency_folder}, some of which write to their test doc and sentinel file",
            f"append a results line to {results_file} and rewrite {recorded_last_run_stamp(paths.results_folder, OUTSIDE_DEPENDENCY_SUITE)}",
            f"unless every check passes, write an alert file and send {TEST_ALERT_RECIPIENT} one message",
        ]
        return print_outside_dependency_output(output)
    try:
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
    summary = None if output["output_state"] == "pass" else f"{output['output_state']}: {'; '.join(output['reasons'])}"
    return print_outside_dependency_output(output, summary)


if __name__ == "__main__":
    sys.stderr.write(
        f"{OUTSIDE_DEPENDENCY_TOOL_NAME}: run it as a package: uv run --project ~/NN python -m nn.test_systems.outside_dependency_tests.{OUTSIDE_DEPENDENCY_TOOL_NAME}\n"
    )
    sys.exit(2)
